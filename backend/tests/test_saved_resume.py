import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.api.live import create_live_app

PATH = "/api/me/resume"


class ResumeStorageTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, DATABASE_URL="", COOKIE_SECURE="0"))
        self.app = create_live_app()
        self.client = self.enterContext(TestClient(self.app))

    def test_private_revision_and_delete(self):
        c = self.client
        self.assertEqual(c.get(PATH).status_code, 401)
        c.post("/api/session")
        data = {"body": "총 경력 3년", "previous": None}
        saved = c.put(PATH, json=data).json()
        self.assertTrue(saved["changed"])
        meta = c.get(PATH + "/revision")
        self.assertEqual(meta.json(), {"revision": saved["revision"]})
        self.assertEqual(meta.headers["cache-control"], "no-store")
        other = self.enterContext(TestClient(self.app))
        other.post("/api/session")
        self.assertEqual(other.get(PATH).json()["body"], "")
        self.assertEqual(c.put(PATH, json=data).status_code, 409)
        data["previous"] = saved["revision"]
        self.assertFalse(c.put(PATH, json=data).json()["changed"])
        data["body"] = "경력 4년"
        result = c.put(PATH, json=data).json()
        self.assertEqual(c.get(PATH).json()["body"], data["body"])
        self.assertEqual(c.get(PATH).headers["cache-control"], "no-store")
        self.assertEqual(c.delete(PATH, params={"previous": saved["revision"]}).status_code, 409)
        self.assertEqual(c.delete(PATH, params={"previous": result["revision"]}).status_code, 200)
        self.assertIsNone(c.get(PATH).json()["revision"])

    def test_file_name_is_kept_with_the_text(self):
        """어떤 파일로 등록했는지 다시 열어도 보인다. 글이 같으면 이름만 바꾸고 다시 비교하지 않는다."""
        c = self.client
        c.post("/api/session")

        def put(body, previous, **name):
            return c.put(PATH, json={"body": body, "previous": previous} | name).json()

        first = put("경력 3년", None, file_name=" 이력서.pdf ")
        self.assertEqual(c.get(PATH).json(), {"body": "경력 3년", "revision": first["revision"], "file_name": "이력서.pdf"})
        same = put("경력 3년", first["revision"], file_name="최종.docx")
        self.assertEqual(same, {"revision": first["revision"], "changed": False})
        self.assertEqual(c.get(PATH).json()["file_name"], "최종.docx")
        typed = put("경력 4년", first["revision"])  # 이름 없이 저장하면 직접 입력한 이력서다
        self.assertIsNone(c.get(PATH).json()["file_name"])
        c.delete(PATH, params={"previous": typed["revision"]})
        self.assertEqual(c.get(PATH).json(), {"body": "", "revision": None, "file_name": None})
        for name in ("", "가" * 201, "이력서\0.pdf"):
            self.assertEqual(c.put(PATH, json={"body": "글", "previous": None, "file_name": name}).status_code, 422)

    def test_invalid_documents_do_not_echo(self):
        self.client.post("/api/session")
        for text in (" ", "private" * 5000, "private\0"):
            r = self.client.put(PATH, json={"body": text, "previous": None})
            self.assertEqual(r.status_code, 422)
            self.assertNotIn("private", r.text)
