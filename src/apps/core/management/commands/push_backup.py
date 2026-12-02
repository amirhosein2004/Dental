"""Upload a database dump to the private backup bucket and verify its size."""
import gzip
import os
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

MAX_KEEP = 10

NOT_CONFIGURED = (
    'The off-site backup bucket is not configured. Set BACKUP_S3_BUCKET, '
    'BACKUP_S3_ACCESS_KEY_ID, BACKUP_S3_SECRET_ACCESS_KEY and '
    'BACKUP_S3_ENDPOINT_URL in deploy/env/.env.<environment>. It must be a '
    'private bucket of its own, never the one media is served from.'
)


class Command(BaseCommand):
    help = 'Upload the newest database dump to the off-site backup bucket.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--name', default=None,
            help='Which dump to send. Defaults to the newest one on disk.',
        )
        parser.add_argument(
            '--backup-dir', type=Path,
            help='Directory containing the dump. Defaults to BACKUP_DIR.',
        )
        parser.add_argument(
            '--keep', type=int, default=None,
            help=f'How many to keep in the bucket (default: BACKUP_S3_KEEP, '
                 f'capped at {MAX_KEEP}).',
        )
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Say what would be sent and removed, and send nothing.',
        )

    def handle(self, *args, **options):
        bucket = getattr(settings, 'BACKUP_S3_BUCKET', '')
        key_id = getattr(settings, 'BACKUP_S3_ACCESS_KEY_ID', '')
        secret = getattr(settings, 'BACKUP_S3_SECRET_ACCESS_KEY', '')
        if not (bucket and key_id and secret):
            raise CommandError(NOT_CONFIGURED)
        if bucket == getattr(settings, 'AWS_STORAGE_BUCKET_NAME', ''):
            raise CommandError('Use a private backup bucket separate from the media bucket.')

        dump = self._dump_to_send(options['name'], options['backup_dir'])
        keep = options['keep']
        if keep is None:
            keep = int(getattr(settings, 'BACKUP_S3_KEEP', MAX_KEEP))
        if keep < 1:
            raise CommandError('--keep must be at least 1')

        prefix = getattr(settings, 'BACKUP_S3_PREFIX', '') or ''
        key = f'{prefix}{dump.name}.gz'

        if options['dry_run']:
            self.stdout.write(f'[dry-run] would send {dump.name} to {bucket}/{key}')
            return

        client = self._client(key_id, secret)

        # gzip first: a pg_dump is text and compresses about ten to one, and
        # the bill is per stored byte. The original is left alone, because
        # restore.sh reads that one uncompressed.
        size = self._upload(client, bucket, key, dump)
        self._verify(client, bucket, key, size)
        self._rotate(client, bucket, prefix, min(keep, MAX_KEEP))

    # ------------------------------------------------------------- the dump
    def _dump_to_send(self, name, directory):
        directory = Path(
            directory or getattr(settings, 'BACKUP_DIR', settings.BASE_DIR / 'backups')
        )

        if name:
            # Basename only. This is called from a shell script on the host
            # while the command runs inside the container, where the same
            # directory lives at a different path.
            path = directory / Path(name).name
            if not path.is_file():
                raise CommandError(f'no such dump: {path}')
            return path

        # Newest by name, not by mtime: the timestamp is in the filename, and
        # a restore touching an older file must not reorder the history.
        dumps = sorted(
            (p for p in directory.glob('dental-*') if p.is_file()), reverse=True,
        )
        if not dumps:
            raise CommandError(f'no dumps in {directory} — run backup_db first')
        return dumps[0]

    # ---------------------------------------------------------------- boto3
    def _client(self, key_id, secret):
        # Imported here rather than at module scope: this command is the only
        # thing in the project that needs boto3 when the media bucket is off,
        # and an import error should name this command rather than break
        # `manage.py help`.
        import boto3

        return boto3.client(
            's3',
            aws_access_key_id=key_id,
            aws_secret_access_key=secret,
            endpoint_url=getattr(settings, 'BACKUP_S3_ENDPOINT_URL', '') or None,
            # SigV4 needs a region string even when the endpoint is explicit;
            # without one botocore raises NoRegionError from inside itself,
            # with nothing in the traceback naming the setting that is missing.
            region_name=getattr(settings, 'BACKUP_S3_REGION_NAME', '') or None,
        )

    def _upload(self, client, bucket, key, dump):
        handle, gz_path = tempfile.mkstemp(suffix='.gz')
        os.close(handle)
        gz = Path(gz_path)

        try:
            with open(dump, 'rb') as raw, gzip.open(gz, 'wb') as packed:
                shutil.copyfileobj(raw, packed)

            size = gz.stat().st_size
            self.stdout.write(
                f'sending {dump.name} as {key} ({size / 1024 / 1024:.1f} MB gz)'
            )

            with open(gz, 'rb') as body:
                client.put_object(
                    Bucket=bucket, Key=key, Body=body,
                    # No ACL: this bucket is private and must stay that way.
                    # The media bucket is the one that sends public-read, and
                    # the two are kept apart precisely so that cannot cross.
                    ContentType='application/gzip',
                )
            return size
        except Exception as exc:
            raise CommandError(f'upload failed: {exc}')
        finally:
            gz.unlink(missing_ok=True)

    def _verify(self, client, bucket, key, size):
        """
        Ask the bucket how big the object it now holds is.

        `put_object` returning is the request being accepted. A truncated
        upload, a proxy that ate the tail, a provider that stored a zero-byte
        object — all of those return too, and all of them look like a working
        backup until the day one is needed.
        """
        try:
            stored = client.head_object(Bucket=bucket, Key=key)['ContentLength']
        except Exception as exc:
            raise CommandError(f'uploaded, but could not read it back: {exc}')

        if stored != size:
            raise CommandError(
                f'{key} is {stored} bytes in the bucket, {size} were sent'
            )

        self.stdout.write(self.style.SUCCESS(f'{key} verified in {bucket}'))

    def _rotate(self, client, bucket, prefix, keep):
        """
        Delete everything past the newest `keep`, the same way `backup_db`
        does on disk: sorted by key, because the timestamp is in the name.
        """
        paginator = client.get_paginator('list_objects_v2')
        keys = []
        for page in paginator.paginate(Bucket=bucket, Prefix=f'{prefix}dental-'):
            keys.extend(item['Key'] for item in page.get('Contents', []))

        stale = sorted(keys, reverse=True)[keep:]
        if not stale:
            self.stdout.write(f'{len(keys)} backup(s) in the bucket, none to remove')
            return

        client.delete_objects(
            Bucket=bucket, Delete={'Objects': [{'Key': k} for k in stale]},
        )
        self.stdout.write(self.style.SUCCESS(
            f'{len(keys) - len(stale)} backup(s) kept, {len(stale)} removed'
        ))
