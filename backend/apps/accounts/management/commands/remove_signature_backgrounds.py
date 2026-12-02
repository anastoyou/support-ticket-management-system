import os
import shutil
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.signature_utils import (
    DEFAULT_SIGNATURE_BG_THRESHOLD,
    remove_bg,
)


SUPPORTED_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}


class Command(BaseCommand):
    help = "One-time script to remove bright/white backgrounds from existing signature images in media/signatures."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dir',
            dest='target_dir',
            default=os.path.join(str(settings.MEDIA_ROOT), 'signatures'),
            help='Directory containing existing signature images (defaults to MEDIA_ROOT/signatures).',
        )
        parser.add_argument(
            '--threshold',
            type=int,
            default=DEFAULT_SIGNATURE_BG_THRESHOLD,
            help=f'Brightness threshold above which pixels become transparent (default: {DEFAULT_SIGNATURE_BG_THRESHOLD}).',
        )
        parser.add_argument(
            '--backup-dir',
            dest='backup_dir',
            default='',
            help='Optional directory where original signature files are backed up before overwriting.',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Preview which files would be modified without writing changes.',
        )

    def handle(self, *args, **options):
        target_dir = os.path.abspath(options['target_dir'])
        threshold = options['threshold']
        backup_dir = os.path.abspath(options['backup_dir']) if options['backup_dir'] else ''
        dry_run = options['dry_run']

        if not os.path.isdir(target_dir):
            raise CommandError(f"Signatures directory does not exist: {target_dir}")

        if backup_dir and not dry_run:
            os.makedirs(backup_dir, exist_ok=True)

        files = sorted(
            name for name in os.listdir(target_dir)
            if not name.startswith('.')
            and os.path.splitext(name)[1].lower() in SUPPORTED_EXTENSIONS
            and os.path.isfile(os.path.join(target_dir, name))
        )

        if not files:
            self.stdout.write(self.style.WARNING(f"No signature images found in {target_dir}"))
            return

        processed = 0
        modified = 0
        skipped_no_ink = 0
        failed = 0

        for name in files:
            src_path = os.path.join(target_dir, name)
            stem, ext = os.path.splitext(name)
            out_path = os.path.join(target_dir, f"{stem}.png")

            try:
                if dry_run:
                    from PIL import Image
                    from apps.accounts.signature_utils import strip_signature_background
                    with Image.open(src_path) as im:
                        _, has_ink, cleared = strip_signature_background(im, threshold=threshold)
                else:
                    if backup_dir:
                        shutil.copy2(src_path, os.path.join(backup_dir, name))
                    has_ink, cleared = remove_bg(src_path, out_path, threshold=threshold)
                    if src_path != out_path and os.path.exists(src_path):
                        os.remove(src_path)

                processed += 1
                if not has_ink:
                    skipped_no_ink += 1
                if cleared > 0:
                    modified += 1
                self.stdout.write(
                    f"{'[DRY-RUN] ' if dry_run else ''}{name}: cleared={cleared} pixels, has_ink={has_ink}"
                )
            except Exception as exc:
                failed += 1
                self.stderr.write(self.style.ERROR(f"Failed processing {name}: {exc}"))

        self.stdout.write(
            self.style.SUCCESS(
                f"Done. processed={processed}, cleared_pixels_in={modified}, no_ink={skipped_no_ink}, failed={failed}"
            )
        )
