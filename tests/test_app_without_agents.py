"""Regression tests for the core application after removing agents."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from mizuyori import ai, archive, config, documents, server
from mizuyori.database import База


class AppWithoutAgents(unittest.TestCase):
    def setUp(self):
        врем = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(врем)
        self.enterContext(patch.object(archive, "ПАПКА", self.root / "archive"))
        self.enterContext(patch.object(documents, "ПАПКА_ДОКУМЕНТОВ", self.root / "docs"))
        self.db = База(self.root / "test.sqlite")
        self.db.подготовить()
        self.settings = config._проверить({"агенты": {"договор_от_рублей": 3333, "учиться_в_фоне": True}})
        with self.db.соединение() as db:
            db.execute("INSERT INTO поручение (название, шаги, статус) VALUES (?, ?, ?)",
                       ("Старое поручение", "[]", "в работе"))
        before = set(threading.enumerate())
        self.app = server.создать_приложение(self.settings, self.db, 8910)
        self.assertEqual(set(threading.enumerate()), before)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_removed_api_and_legacy_data_stays(self):
        for path in ("/api/agents", "/api/missions", "/api/mcp", "/api/soul",
                     "/api/work-agents", "/static/agents.js", "/static/missions.js"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
        with self.db.соединение() as db:
            self.assertEqual(db.execute("SELECT статус FROM поручение").fetchone()[0], "в работе")
        self.assertEqual(self.settings["документы"]["договор_от_рублей"], 3333)

    def test_chat_answer_one_call_no_dispatch(self):
        self.settings["ии"].update(включён=True, ключ="test", модель="mock", память=False)
        with patch.object(ai, "ответ_потоком", return_value=iter(["Обычный ", "ответ."])) as completion:
            result = self.client.post("/api/chat", json={"текст": "Проверь отчёт"})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(completion.call_count, 1)
        self.assertIn("Обычный ответ.", self.client.get("/api/chat").text)
        with self.db.соединение() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM поручение").fetchone()[0], 1)

    def test_manual_memory_tasks_and_work(self):
        self.assertEqual(self.client.post("/api/tasks", json={"текст": "Сверить путевые"}).status_code, 201)
        self.assertEqual(self.client.post("/api/memory", json={"факт": "Тестовый факт"}).status_code, 201)
        graph = self.client.get("/api/brain").json()
        self.assertEqual(graph["память"][0]["факт"], "Тестовый факт")
        self.assertEqual(graph["задачи"][0]["текст"], "Сверить путевые")
        self.assertEqual(self.client.post("/api/work/автомобили",
                                         json={"марка": "Тест", "госномер": "А123БВ25", "топливо": "ДТ"}).status_code, 201)
        self.assertEqual(self.client.get("/api/work/waybills", params={"month": "2026-10"}).status_code, 200)
        self.assertEqual(self.client.get("/api/work/timesheet", params={"month": "2026-10"}).status_code, 200)
        self.assertEqual(self.client.get("/api/archive/tree").status_code, 200)

    def test_explicit_estimate_confirmation_uses_id_not_general_yes(self):
        vehicle = self.client.post("/api/work/автомобили", json={"марка": "Тест", "госномер": "А123БВ25"}).json()
        estimate = {
            "объект": "Тест", "исполнитель": "Мастерская", "заказчик": "Гараж", "дата": "2026-10-04",
            "номер": "77", "итого": 1250, "ндс": "нет", "позиции": [], "замечания": [],
        }
        with self.db.соединение() as db:
            key = db.execute("INSERT INTO раб_сметы (имя, файл, данные, автомобиль_id) VALUES (?, ?, ?, ?)",
                             ("смета.txt", str(self.root / "missing.txt"), json.dumps(estimate), vehicle["id"])).lastrowid
        self.client.post("/api/chat", json={"текст": "да"})
        self.client.post("/api/chat", json={"текст": "подтверждаю смету 999"})
        with self.db.соединение() as db:
            self.assertEqual(db.execute("SELECT статус FROM раб_сметы").fetchone()[0], "на проверке")
        with patch.object(ai, "ответ_потоком", side_effect=AssertionError("No AI needed for confirmation")):
            result = self.client.post("/api/chat", json={"текст": f"подтверждаю смету {key}"})
            self.assertIn("подтверждена", result.text)
            self.assertIn("/api/work/files/document/", result.text)
            self.client.post("/api/chat", json={"текст": f"подтверждаю смету {key}"})
        self.assertEqual(len(list(documents.ПАПКА_ДОКУМЕНТОВ.glob("*.docx"))), 3)
        with self.db.соединение() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM раб_ремонты").fetchone()[0], 1)
