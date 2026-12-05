import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

test_database = tempfile.TemporaryDirectory()
os.environ["AUTH_DATABASE_PATH"] = str(Path(test_database.name) / "auth.sqlite3")

from fastapi.testclient import TestClient

import main


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        main.DATABASE_PATH = Path(test_database.name) / f"{self.id().split('.')[-1]}.sqlite3"
        main.initialize_database()
        main.pdf_storage.clear()
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        for suffix in ("", "-shm", "-wal"):
            Path(f"{main.DATABASE_PATH}{suffix}").unlink(missing_ok=True)

    def register(self, email="reader@example.com", password="correct-horse-42"):
        response = self.client.post(
            "/auth/register",
            json={"name": "PDF Reader", "email": email, "password": password},
        )
        return response

    def auth_headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_registration_login_and_duplicate_email(self):
        registered = self.register(email=" Reader@Example.com ")
        self.assertEqual(registered.status_code, 201)
        registration_data = registered.json()
        self.assertEqual(registration_data["user"]["email"], "reader@example.com")
        self.assertEqual(registration_data["token_type"], "bearer")

        profile = self.client.get(
            "/auth/me", headers=self.auth_headers(registration_data["access_token"])
        )
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.json()["user"]["name"], "PDF Reader")

        duplicate = self.register()
        self.assertEqual(duplicate.status_code, 409)

        login = self.client.post(
            "/auth/login",
            json={"email": "READER@example.com", "password": "correct-horse-42"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertNotEqual(login.json()["access_token"], registration_data["access_token"])

        invalid_login = self.client.post(
            "/auth/login",
            json={"email": "reader@example.com", "password": "incorrect-password"},
        )
        self.assertEqual(invalid_login.status_code, 401)

    def test_pdf_routes_require_auth_and_documents_are_isolated(self):
        self.assertEqual(self.client.post("/query", json={"question": "What is this?"}).status_code, 401)
        self.assertEqual(self.client.post("/upload").status_code, 401)

        reader = self.register().json()
        other_reader = self.register(email="other@example.com").json()
        main.pdf_storage[f"user:{reader['user']['id']}"] = {
            "text": "Reader one's private PDF text.",
            "filename": "reader.pdf",
        }

        with patch.object(main, "ChatGoogleGenerativeAI") as llm_factory:
            llm_factory.return_value.invoke.return_value = SimpleNamespace(content="Answer.")
            answer = self.client.post(
                "/query",
                headers=self.auth_headers(reader["access_token"]),
                json={"question": "What is in my PDF?"},
            )
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(answer.json()["answer"], "Answer.")
            history_id = answer.json()["history_id"]

        conversation = self.client.get(
            f"/history/{history_id}", headers=self.auth_headers(reader["access_token"])
        )
        self.assertEqual(conversation.status_code, 200)
        self.assertEqual(conversation.json()["entry"]["answer"], "Answer.")

        history = self.client.get(
            "/history", headers=self.auth_headers(reader["access_token"])
        )
        self.assertEqual(history.status_code, 200)
        history_entry = history.json()["history"][0]
        self.assertEqual(history_entry["question"], "What is in my PDF?")
        self.assertEqual(history_entry["answer"], "Answer.")
        self.assertEqual(history_entry["filename"], "reader.pdf")

        self.client.post(
            "/auth/logout", headers=self.auth_headers(reader["access_token"])
        )
        new_session = self.client.post(
            "/auth/login",
            json={"email": "reader@example.com", "password": "correct-horse-42"},
        ).json()
        restored_history = self.client.get(
            "/history", headers=self.auth_headers(new_session["access_token"])
        )
        self.assertEqual(
            restored_history.json()["history"][0]["question"], "What is in my PDF?"
        )

        other_answer = self.client.post(
            "/query",
            headers=self.auth_headers(other_reader["access_token"]),
            json={"question": "What is in my PDF?"},
        )
        self.assertEqual(other_answer.status_code, 400)
        unauthorized_conversation = self.client.get(
            f"/history/{history_id}",
            headers=self.auth_headers(other_reader["access_token"]),
        )
        self.assertEqual(unauthorized_conversation.status_code, 404)

    def test_guest_can_query_but_history_is_not_persisted(self):
        guest_session = "guest-session-0123456789abcdef"
        guest_hash = hashlib.sha256(guest_session.encode("ascii")).hexdigest()
        main.pdf_storage[f"guest:{guest_hash}"] = {
            "text": "Guest PDF text.",
            "filename": "guest.pdf",
        }

        with patch.object(main, "ChatGoogleGenerativeAI") as llm_factory:
            llm_factory.return_value.invoke.return_value = SimpleNamespace(content="Guest answer.")
            answer = self.client.post(
                "/query",
                headers={"X-Guest-Session": guest_session},
                json={"question": "What is in the document?"},
            )

        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["answer"], "Guest answer.")
        self.assertEqual(self.client.get("/history").status_code, 401)

    def test_cors_preflight_allows_auth_and_guest_headers(self):
        response = self.client.options(
            "/query",
            headers={
                "Origin": "http://localhost:5500",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type,x-guest-session",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers["access-control-allow-origin"], "http://localhost:5500"
        )

    def test_logout_revokes_session(self):
        token = self.register().json()["access_token"]
        headers = self.auth_headers(token)

        logout = self.client.post("/auth/logout", headers=headers)
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(self.client.get("/auth/me", headers=headers).status_code, 401)


if __name__ == "__main__":
    unittest.main()
