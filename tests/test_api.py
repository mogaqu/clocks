import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from server.app import main


class ApiTests(unittest.TestCase):
    def test_health_is_public(self):
        response = TestClient(main.app).get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])

    def test_read_api_key_is_required_before_database_access(self):
        with patch.dict(os.environ, {"WATCH_API_KEY": "read-secret"}), patch.object(
            main, "_ensure_indexes", side_effect=AssertionError("database should not be touched")
        ):
            response = TestClient(main.app).get("/api/videos")
        self.assertEqual(response.status_code, 401)

    def test_file_endpoint_streams_partial_gridfs_file_with_range(self):
        raw = b"0123456789"

        class FakeVideos:
            def find_one(self, query):
                return {
                    "videoId": "a" * 32,
                    "title": "Sample",
                    "fileId": "gridfs-file-id",
                    "sizeBytes": len(raw),
                    "sha256": "f" * 64,
                    "status": "ready",
                }

        class FakeDb:
            videos = FakeVideos()

        class FakeGridOut(io.BytesIO):
            def __init__(self, value):
                super().__init__(value)
                self.length = len(value)

        class FakeGridFS:
            def open_download_stream(self, _file_id):
                return FakeGridOut(raw)

        patches = [
            patch.dict(os.environ, {"WATCH_API_KEY": "read-secret"}),
            patch.object(main, "_ensure_indexes"),
            patch.object(main, "_db", return_value=FakeDb()),
            patch.object(main, "_gridfs", return_value=FakeGridFS()),
        ]
        with patches[0], patches[1], patches[2], patches[3]:
            response = TestClient(main.app).get(
                "/api/videos/" + "a" * 32 + "/file",
                headers={"Authorization": "Bearer read-secret", "Range": "bytes=2-4"},
            )
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b"234")
        self.assertEqual(response.headers["content-range"], "bytes 2-4/10")

    def test_range_parser(self):
        self.assertEqual(main._parse_range("bytes=10-19", 100), (10, 19))
        self.assertEqual(main._parse_range("bytes=90-", 100), (90, 99))
        self.assertEqual(main._parse_range("bytes=-10", 100), (90, 99))
        self.assertIsNone(main._parse_range("bytes=100-", 100))
        self.assertIsNone(main._parse_range("items=1-2", 100))

    def test_gridfs_upload_streams_file_in_bounded_chunks(self):
        class FakeGridFile:
            _id = "gridfs-file-id"

            def __init__(self):
                self.data = bytearray()
                self.closed = False
                self.aborted = False

            def write(self, chunk):
                self.data.extend(chunk)

            def close(self):
                self.closed = True

            def abort(self):
                self.aborted = True

        class FakeGridFS:
            def __init__(self):
                self.file = FakeGridFile()
                self.args = None

            def open_upload_stream(self, **kwargs):
                self.args = kwargs
                return self.file

        fake_fs = FakeGridFS()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "source.bin"
            payload = bytes(range(256)) * 5000
            path.write_bytes(payload)
            with patch.object(main, "_gridfs", return_value=fake_fs):
                file_id = main._upload_path_to_gridfs(path, "source.bin", {"kind": "source"})
        self.assertEqual(file_id, "gridfs-file-id")
        self.assertEqual(bytes(fake_fs.file.data), payload)
        self.assertTrue(fake_fs.file.closed)
        self.assertFalse(fake_fs.file.aborted)
        self.assertEqual(fake_fs.args["metadata"], {"kind": "source"})
        self.assertEqual(fake_fs.args["chunk_size_bytes"], 1024 * 1024)

    def test_admin_upload_streams_raw_body_to_storage_function(self):
        with patch.dict(os.environ, {"ADMIN_API_KEY": "admin-secret", "MAX_ZVD_BYTES": "1024"}), patch.object(
            main, "_store_zvd", return_value={"id": "video-1", "title": "Sample"}
        ) as store:
            response = TestClient(main.app).post(
                "/api/admin/videos",
                content=b"small-test-body",
                headers={"X-API-Key": "admin-secret", "X-Video-Title": "Sample"},
            )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["video"]["id"], "video-1")
        self.assertEqual(store.call_args.args[1], "Sample")

    def test_admin_mp4_upload_streams_to_storage_and_enqueues_job(self):
        queued = {}
        with patch.dict(os.environ, {"ADMIN_API_KEY": "admin-secret", "MAX_SOURCE_BYTES": "1024"}), patch.object(
            main, "_upload_source_object", return_value="gridfs-source-id"
        ) as store_source, patch.object(
            main, "_insert_admin_job", side_effect=lambda job: queued.update(job)
        ), patch.object(main._worker_wake, "set"):
            response = TestClient(main.app).post(
                "/api/admin/uploads",
                content=b"synthetic-mp4-data",
                headers={
                    "X-API-Key": "admin-secret",
                    "X-Video-Title-Encoded": "Episode%201",
                    "Content-Type": "video/mp4",
                },
            )
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["job"]["id"]
        self.assertEqual(response.json()["job"]["title"], "Episode 1")
        self.assertEqual(queued["jobId"], job_id)
        self.assertEqual(queued["sourceType"], "admin-upload")
        self.assertEqual(queued["status"], "queued")
        self.assertEqual(queued["fileSize"], len(b"synthetic-mp4-data"))
        self.assertEqual(queued["sourceFileId"], "gridfs-source-id")
        self.assertEqual(store_source.call_args.args[1], "sources/" + job_id + ".mp4")

    def test_admin_mp4_upload_rejects_over_limit(self):
        with patch.dict(os.environ, {"ADMIN_API_KEY": "admin-secret", "MAX_SOURCE_BYTES": "8"}), patch.object(
            main, "_upload_source_object"
        ) as store_source:
            response = TestClient(main.app).post(
                "/api/admin/uploads",
                content=b"0123456789",
                headers={"X-API-Key": "admin-secret", "Content-Type": "video/mp4"},
            )
        self.assertEqual(response.status_code, 413)
        store_source.assert_not_called()

    def test_admin_upload_job_encodes_and_cleans_up_source(self):
        updates = []

        class FakeJobs:
            def update_one(self, query, update):
                updates.append((query, update))

        class FakeDb:
            jobs = FakeJobs()

        def fake_download(_file_id, destination, _max_bytes):
            destination.write_bytes(b"synthetic source")
            return destination.stat().st_size

        def fake_run(command, **_kwargs):
            output_prefix = Path(command[command.index("--out") + 1])
            Path(str(output_prefix) + ".zvd").write_bytes(b"synthetic encoded output")
            return type("Result", (), {"returncode": 0, "stderr": ""})()

        tempdirs = []
        real_tempdir = main.tempfile.TemporaryDirectory

        def recording_tempdir(**kwargs):
            tempdir = real_tempdir(**kwargs)
            tempdirs.append(tempdir.name)
            return tempdir

        job_id = "c" * 32
        job = {
            "jobId": job_id,
            "sourceType": "admin-upload",
            "sourceFileId": "gridfs-source-id",
            "fileSize": 16,
            "title": "Episode",
        }
        with patch.object(main, "_db", return_value=FakeDb()), patch.object(
            main, "_download_source_object", side_effect=fake_download
        ), patch.object(main.subprocess, "run", side_effect=fake_run), patch.object(
            main, "_store_zvd", return_value={"id": "video-1", "title": "Episode", "sizeBytes": 123}
        ) as store_video, patch.object(main, "_delete_source_object") as delete_source, patch.object(
            main, "_send_telegram_message"
        ), patch.object(main.tempfile, "TemporaryDirectory", side_effect=recording_tempdir):
            main._process_job(job)

        self.assertEqual(updates[0][0], {"jobId": job_id})
        self.assertEqual(updates[0][1]["$set"]["status"], "ready")
        self.assertEqual(updates[0][1]["$set"]["videoId"], "video-1")
        self.assertEqual(store_video.call_args.args[2], "admin-upload")
        delete_source.assert_called_once_with(job["sourceFileId"])
        # После конвертации на диске сервера не должно оставаться ни источника, ни .zvd.
        self.assertEqual(len(tempdirs), 1)
        self.assertFalse(Path(tempdirs[0]).exists())

    def test_admin_job_status_requires_key_and_returns_job(self):
        job_id = "b" * 32

        class FakeJobs:
            def find_one(self, query):
                return {"jobId": job_id, "title": "Episode 1", "status": "processing"}

        class FakeDb:
            jobs = FakeJobs()

        with patch.dict(os.environ, {"ADMIN_API_KEY": "admin-secret"}), patch.object(
            main, "_ensure_indexes"
        ), patch.object(main, "_db", return_value=FakeDb()):
            unauthorized = TestClient(main.app).get("/api/admin/jobs/" + job_id)
            response = TestClient(main.app).get(
                "/api/admin/jobs/" + job_id,
                headers={"X-API-Key": "admin-secret"},
            )
        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["job"]["status"], "processing")
        self.assertEqual(response.json()["job"]["title"], "Episode 1")

    def test_admin_library_lists_and_deletes_gridfs_videos(self):
        video_id = "d" * 32
        deleted_files = []
        deleted_records = []
        video = {
            "videoId": video_id,
            "fileId": "gridfs-video-id",
            "title": "Old episode",
            "sizeBytes": 77,
            "durationSeconds": 1,
            "fps": 6,
            "frames": 6,
            "width": 160,
            "height": 120,
            "createdAt": "today",
            "status": "ready",
        }

        class FakeCursor(list):
            def sort(self, *_args):
                return self

            def limit(self, _count):
                return self

        class FakeVideos:
            def find(self, _query):
                return FakeCursor([video])

            def find_one(self, _query):
                return video

            def delete_one(self, query):
                deleted_records.append(query)

        class FakeDb:
            videos = FakeVideos()

        class FakeGridFS:
            def delete(self, file_id):
                deleted_files.append(file_id)

        with patch.dict(os.environ, {"ADMIN_API_KEY": "admin-secret"}), patch.object(
            main, "_ensure_indexes"
        ), patch.object(main, "_db", return_value=FakeDb()), patch.object(
            main, "_gridfs", return_value=FakeGridFS()
        ):
            client = TestClient(main.app)
            listing = client.get("/api/admin/videos", headers={"X-API-Key": "admin-secret"})
            removal = client.delete(
                "/api/admin/videos/" + video_id,
                headers={"X-API-Key": "admin-secret"},
            )
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["videos"][0]["title"], "Old episode")
        self.assertEqual(removal.status_code, 200, removal.text)
        self.assertEqual(deleted_files, ["gridfs-video-id"])
        self.assertEqual(deleted_records, [{"videoId": video_id}])

    def test_admin_upload_page_is_available(self):
        response = TestClient(main.app).get("/admin")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Загрузить и упаковать", response.text)
        self.assertIn("50 MiB", response.text)
        self.assertIn("Удалить", response.text)

    def test_telegram_webhook_ignores_non_video_updates(self):
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "hook-secret"}):
            response = TestClient(main.app).post(
                "/webhook/telegram",
                headers={"X-Telegram-Bot-Api-Secret-Token": "hook-secret"},
                json={"update_id": 17, "message": {"text": "hello"}},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ignored"])

    def test_telegram_webhook_checks_secret(self):
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "hook-secret"}):
            response = TestClient(main.app).post(
                "/webhook/telegram",
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
                json={"update_id": 17, "message": {"text": "hello"}},
            )
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
