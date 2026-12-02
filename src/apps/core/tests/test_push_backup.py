"""Verify uploaded database dumps and rotate only Dental backup keys."""
import gzip
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

COMMAND = 'push_backup'

CONFIGURED = dict(
    BACKUP_S3_BUCKET='backup-test',
    BACKUP_S3_ACCESS_KEY_ID='key',
    BACKUP_S3_SECRET_ACCESS_KEY='secret',
    BACKUP_S3_ENDPOINT_URL='https://s3.example',
    BACKUP_S3_REGION_NAME='ir-thr-at1',
    BACKUP_S3_PREFIX='db/',
    BACKUP_S3_KEEP=3,
)


class _BackupDir(TestCase):
    """A directory with dumps in it, and a bucket that behaves."""

    def setUp(self):
        self.directory = Path(tempfile.mkdtemp())
        self.addCleanup(self._clean)
        self.sent = None

        self.client = MagicMock()
        # Read the body the way boto3 does, and keep it: the command deletes
        # its temporary gzip as soon as the upload returns, so anything the
        # assertions want has to be taken while the call is happening.
        self.client.put_object.side_effect = self._record_put
        # The bucket reports back what was sent, which is the answer that
        # means "delivered". Individual tests override it to misbehave.
        self.client.head_object.side_effect = lambda Bucket, Key: {
            'ContentLength': len(self.sent)
        }
        self.client.get_paginator.return_value.paginate.return_value = [{}]

    def _record_put(self, **kwargs):
        self.sent = kwargs['Body'].read()
        return {}

    def _clean(self):
        for path in self.directory.glob('*'):
            path.unlink()
        self.directory.rmdir()

    def dump(self, name='dental-20260925-030000.sql', content=b'-- dump\n'):
        path = self.directory / name
        path.write_bytes(content)
        return path

    def run_command(self, *args, **overrides):
        with override_settings(BACKUP_DIR=self.directory, **(CONFIGURED | overrides)):
            with patch('boto3.client', return_value=self.client):
                call_command(COMMAND, *args)


class ConfigurationTests(TestCase):
    def test_it_refuses_when_no_bucket_is_configured(self):
        """
        Silence here would be worse than a failure: `backup.sh` deletes the
        local dump once something reports the upload confirmed.
        """
        with override_settings(BACKUP_S3_BUCKET=''):
            with self.assertRaises(CommandError) as caught:
                call_command(COMMAND)

        self.assertIn('not configured', str(caught.exception))

    def test_and_says_the_bucket_must_not_be_the_media_one(self):
        with override_settings(BACKUP_S3_BUCKET=''):
            with self.assertRaises(CommandError) as caught:
                call_command(COMMAND)

        self.assertIn('private bucket', str(caught.exception))


class UploadTests(_BackupDir):
    @override_settings(AWS_STORAGE_BUCKET_NAME='backup-test')
    def test_it_never_uploads_to_the_media_bucket(self):
        self.dump()
        with self.assertRaisesMessage(CommandError, 'separate from the media bucket'):
            self.run_command()
        self.client.put_object.assert_not_called()

    def test_it_sends_the_newest_dump(self):
        self.dump('dental-20260101-030000.sql')
        self.dump('dental-20260925-030000.sql')

        self.run_command()

        key = self.client.put_object.call_args.kwargs['Key']
        self.assertEqual(key, 'db/dental-20260925-030000.sql.gz')

    def test_the_body_is_the_dump_gzipped(self):
        self.dump(content=b'-- the whole database\n')

        self.run_command()

        self.assertEqual(gzip.decompress(self.sent), b'-- the whole database\n')

    def test_a_named_dump_is_taken_by_basename(self):
        """
        The script calls this from the host while it runs in the container,
        where the same directory is at a different path — so a full path from
        the caller would not resolve here.
        """
        self.dump('dental-20260101-030000.sql')
        self.dump('dental-20260925-030000.sql')

        self.run_command('--name', '/srv/dental/backups/dental-20260101-030000.sql')

        key = self.client.put_object.call_args.kwargs['Key']
        self.assertEqual(key, 'db/dental-20260101-030000.sql.gz')

    def test_a_name_that_is_not_there_is_an_error(self):
        self.dump()

        with self.assertRaises(CommandError):
            self.run_command('--name', 'dental-19990101-000000.sql')

    def test_an_empty_directory_is_an_error(self):
        with self.assertRaises(CommandError) as caught:
            self.run_command()

        self.assertIn('no dumps', str(caught.exception))

    def test_dry_run_sends_nothing(self):
        self.dump()

        self.run_command('--dry-run')

        self.client.put_object.assert_not_called()


class VerificationTests(_BackupDir):
    def test_a_short_object_is_a_failure(self):
        """
        `put_object` returning means the request was accepted. A truncated
        upload returns too, and looks like a working backup until the day one
        is needed.
        """
        self.dump()
        self.client.head_object.side_effect = lambda Bucket, Key: {
            'ContentLength': 3
        }

        with self.assertRaises(CommandError) as caught:
            self.run_command()

        self.assertIn('bytes in the bucket', str(caught.exception))

    def test_an_object_that_cannot_be_read_back_is_a_failure(self):
        self.dump()
        self.client.head_object.side_effect = Exception('NoSuchKey')

        with self.assertRaises(CommandError) as caught:
            self.run_command()

        self.assertIn('could not read it back', str(caught.exception))


class RotationTests(_BackupDir):
    def _bucket_holds(self, *keys):
        self.client.get_paginator.return_value.paginate.return_value = [
            {'Contents': [{'Key': k} for k in keys]}
        ]

    def test_it_deletes_everything_past_keep(self):
        self.dump()
        self._bucket_holds(
            'db/dental-20260925-030000.sql.gz',
            'db/dental-20260924-030000.sql.gz',
            'db/dental-20260923-030000.sql.gz',
            'db/dental-20260922-030000.sql.gz',
            'db/dental-20260921-030000.sql.gz',
        )

        self.run_command()

        deleted = self.client.delete_objects.call_args.kwargs['Delete']['Objects']
        self.assertEqual(
            [item['Key'] for item in deleted],
            ['db/dental-20260922-030000.sql.gz', 'db/dental-20260921-030000.sql.gz'],
        )

    def test_bucket_retention_cannot_exceed_ten(self):
        keys = [f'db/dental-202609{day:02d}-030000.sql.gz' for day in range(14, 26)]
        self.dump()
        self._bucket_holds(*keys)

        for args in ((), ('--keep', '30')):
            with self.subTest(args=args):
                self.client.delete_objects.reset_mock()
                self.run_command(*args, BACKUP_S3_KEEP=30)
                self.client.delete_objects.assert_called_once_with(
                    Bucket='backup-test',
                    Delete={'Objects': [{'Key': key} for key in reversed(keys[:2])]},
                )

    def test_nothing_is_deleted_while_under_the_limit(self):
        self.dump()
        self._bucket_holds('db/dental-20260925-030000.sql.gz')

        self.run_command()

        self.client.delete_objects.assert_not_called()

    def test_rotation_only_looks_under_the_prefix(self):
        """One bucket can hold more than one thing; this owns `db/dental-*`."""
        self.dump()

        self.run_command()

        prefix = self.client.get_paginator.return_value.paginate.call_args
        self.assertEqual(prefix.kwargs['Prefix'], 'db/dental-')
