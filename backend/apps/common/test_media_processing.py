import io
import os
import shutil
import subprocess
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from apps.common import media_processing
from apps.common.models import Media, MediaProcessingJob

FFMPEG = (r'C:\ffmpeg\bin\ffmpeg.exe' if os.path.exists(r'C:\ffmpeg\bin\ffmpeg.exe')
          else shutil.which('ffmpeg'))


def photo(width=3000, height=2000, fmt='JPEG'):
    buffer = io.BytesIO()
    Image.new('RGB', (width, height), 'white').save(buffer, fmt)
    return buffer.getvalue()


class MediaProcessingTests(TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=folder)
        override.enable()
        self.addCleanup(override.disable)

        self.user = get_user_model().objects.create_superuser(
            username='up', password='pwd', full_name='Up Loader')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def upload(self, content, name='a.jpg', **extra):
        res = self.client.post('/api/common/media/', {
            'file_url': SimpleUploadedFile(name, content), 'file_name': name, **extra})
        self.assertEqual(res.status_code, 201, res.data)
        return Media.objects.get(pk=res.data['media_id'])

    def saved(self, media):
        with open(media.file_url.path, 'rb') as f:
            return f.read()

    def test_upload_only_saves_and_queues(self):
        content = photo()
        with mock.patch.object(media_processing, 'render_image') as render:
            media = self.upload(content)
        render.assert_not_called()
        self.assertEqual(self.saved(media), content)
        self.assertTrue(MediaProcessingJob.objects.filter(media=media).exists())

    def test_photo_is_replaced_under_the_same_name(self):
        media = self.upload(photo())
        name, url = media.file_url.name, media.versioned_url
        media_processing.process_pending()

        media.refresh_from_db()
        self.assertEqual(media.file_url.name, name)
        self.assertNotEqual(media.versioned_url, url)
        with Image.open(media.file_url.path) as img:
            self.assertEqual(img.size, (1920, 1280))
            self.assertLess(img.convert('L').getpixel((20, 1265)), 200)  # watermark box
            self.assertGreater(img.convert('L').getpixel((1900, 20)), 240)
        self.assertFalse(MediaProcessingJob.objects.exists())
        self.assertEqual(len(os.listdir(os.path.dirname(media.file_url.path))), 1)

    def test_documents_and_audio_are_left_alone(self):
        self.upload(b'%PDF-1.4', name='bill.pdf')
        self.upload(b'abc', name='note.mp3')
        self.assertFalse(MediaProcessingJob.objects.exists())

    def test_replacement_file_is_processed(self):
        media = self.upload(photo(), rotation=90)
        media_processing.process_pending()
        res = self.client.patch(f'/api/common/media/{media.pk}/', {
            'file_url': SimpleUploadedFile('b.jpg', photo(2400, 1200))})
        self.assertEqual(res.status_code, 200, res.data)
        media_processing.process_pending()
        media.refresh_from_db()
        with Image.open(media.file_url.path) as img:
            self.assertEqual(img.size, (1920, 960))

    def test_other_edits_do_not_process_again(self):
        media = self.upload(photo())
        media_processing.process_pending()
        res = self.client.patch(f'/api/common/media/{media.pk}/', {'file_name': 'renamed.jpg'})
        self.assertEqual(res.status_code, 200, res.data)
        self.assertFalse(MediaProcessingJob.objects.exists())

    def test_rotating_before_processing_is_applied_once(self):
        media = self.upload(photo(), rotation=90)
        res = self.client.post(f'/api/common/media/{media.pk}/rotate/', {'angle': 180})
        self.assertEqual(res.data['rotation'], 270)
        media_processing.process_pending()
        media.refresh_from_db()
        self.assertEqual(media.rotation, 0)
        with Image.open(media.file_url.path) as img:
            self.assertEqual(img.size, (1280, 1920))

    def test_rotating_during_processing_is_not_lost(self):
        media = self.upload(photo())
        real, calls = media_processing.render_image, []

        def rotate_meanwhile(*args):
            calls.append(args)
            if len(calls) == 1:
                self.client.post(f'/api/common/media/{media.pk}/rotate/', {'angle': 90})
            return real(*args)

        with mock.patch.object(media_processing, 'render_image', rotate_meanwhile):
            media_processing.process_pending()
        self.assertEqual(len(calls), 2)
        with Image.open(media.file_url.path) as img:
            self.assertEqual(img.size, (1280, 1920))

    def test_deleting_during_processing(self):
        media = self.upload(photo())
        path, real = media.file_url.path, media_processing.render_image

        def delete_meanwhile(*args):
            real(*args)
            Media.objects.filter(pk=media.pk).delete()

        with mock.patch.object(media_processing, 'render_image', delete_meanwhile):
            media_processing.process_pending()
        self.assertFalse(os.path.exists(path + '.processing.jpg'))

    def test_failure_keeps_the_original_and_stops_after_three_attempts(self):
        media = self.upload(b'not a photo')
        good = self.upload(photo(), name='good.jpg')
        with self.assertLogs(media_processing.logger, 'ERROR') as logs:
            media_processing.process_pending()
        self.assertEqual(len(logs.records), 3)
        self.assertEqual(self.saved(media), b'not a photo')
        self.assertEqual(MediaProcessingJob.objects.get().media, media)
        with Image.open(good.file_url.path) as img:
            self.assertEqual(img.size, (1920, 1280))

    def make_video(self, *args):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        source, out = os.path.join(folder, 's.mp4'), os.path.join(folder, 'o.mp4')
        subprocess.run([FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:r=10:d=1',
                        '-pix_fmt', 'yuv420p', source], check=True)
        subprocess.run([FFMPEG, '-v', 'error', *args, '-i', source, '-c', 'copy', out], check=True)
        with open(out, 'rb') as f:
            return f.read()

    def video_info(self, media):
        return subprocess.run([FFMPEG, '-hide_banner', '-i', media.file_url.path],
                              capture_output=True, text=True).stderr

    def test_video_rotation(self):
        if not FFMPEG:
            self.skipTest('FFmpeg is not installed')
        content = self.make_video('-display_rotation', '90')  # as a phone saves a portrait video
        portrait = self.upload(content, name='a.mp4')
        turned = self.upload(content, name='b.mp4', rotation=90)
        media_processing.process_pending()

        self.assertIn('240x320', self.video_info(portrait))
        self.assertIn('320x240', self.video_info(turned))
        self.assertNotIn('displaymatrix', self.video_info(portrait))
        turned.refresh_from_db()
        self.assertEqual(turned.rotation, 0)
        self.assertFalse(MediaProcessingJob.objects.exists())

    def test_voice_note_saved_as_webm_is_left_alone(self):
        if not FFMPEG:
            self.skipTest('FFmpeg is not installed')
        content = subprocess.run([FFMPEG, '-v', 'error', '-f', 'lavfi', '-i', 'sine=440:d=1',
                                  '-c:a', 'libopus', '-f', 'webm', '-'],
                                 check=True, capture_output=True).stdout
        media = self.upload(content, name='voice_note.webm')
        media_processing.process_pending()
        self.assertEqual(self.saved(media), content)
        self.assertFalse(MediaProcessingJob.objects.exists())
