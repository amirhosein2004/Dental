"""
Cache-invalidation wiring for the About singleton and the practices.
Also bumps the shared cache groups so cross-app cached views (home, about,
contact) re-render immediately after edits.
"""
from django.db.models.signals import post_delete, post_migrate, post_save
from django.dispatch import receiver

from utils.http.cache import invalidate_group

from .context_processors import invalidate_about_info_cache
from .models import About, Branch


@receiver([post_save, post_delete], sender=About)
def _bust_on_about_change(sender, **kwargs):
    invalidate_about_info_cache()
    invalidate_group('home')
    invalidate_group('about')
    invalidate_group('contact')


@receiver([post_save, post_delete], sender=Branch)
def _bust_on_branch_change(sender, **kwargs):
    # The footer renders every branch on every page, and that comes from the
    # context processor's own cache — bumping the view groups alone would
    # leave a stale address in the footer of every cached page.
    invalidate_about_info_cache()
    # Opening hours live here now, and the contact page caches them.
    invalidate_group('contact')
    invalidate_group('home')


@receiver(post_migrate)
def populate_branch_links(sender, plan=None, using='default', **kwargs):
    # Only seed the existing Quchan listing when the link columns are added.
    # Clearing a link in the editor must survive subsequent deployments.
    if sender.label != 'about' or not any(
        not backwards and migration.app_label == 'about' and migration.name == '0005_branch_navigation_links'
        for migration, backwards in plan or ()
    ):
        return
    branches = Branch.objects.using(using).filter(map_link='https://nshn.ir/7aQbWxczIdNeTk')
    branches.filter(balad_link='').update(
        balad_link='https://balad.ir/p/دندانپزشکی-دکتر-بهمدی-بابایی-qouchan_medical-clinic-1Fq986swvNhKE9',
    )
    branches.filter(google_maps_link='').update(
        google_maps_link='https://www.google.com/maps?cid=6116835278517550885',
    )
    invalidate_about_info_cache()
    invalidate_group('contact')
