import tempfile
import unittest
from pathlib import Path

from mizuyori import knowledge
from mizuyori.database import База


class Знания(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.база = База(Path(self.t.name) / "t.db"); self.база.подготовить()
        knowledge.подключить(self.база)

    def tearDown(self):
        self.t.cleanup()

    # --- 10. общий справочник
    def test_справочник_по_алиасу_и_госномеру(self):
        with self.база.соединение() as с:
            с.execute("INSERT INTO раб_автомобили (марка, модель, госномер, топливо) VALUES ('Toyota', 'Hilux', 'А123ВС', 'ДТ')")
        knowledge.добавить("техника", "Toyota Hilux", "хайлюкс, белый пикап", "возит бригаду мостовиков")
        справка = knowledge.справка("страховка на хайлюкс")
        self.assertIn("Toyota Hilux", справка)
        self.assertIn("возит бригаду мостовиков", справка)
        self.assertIn("ДТ", справка)                       # живые данные склеились с ручной записью
        self.assertIn("Toyota Hilux", knowledge.справка("фильтр для а 123 вс"))
        self.assertEqual(knowledge.найти("погода во Владивостоке"), [])

    def test_контрагент_из_работы_виден_по_названию_и_инн(self):
        with self.база.соединение() as с:
            с.execute("INSERT INTO раб_контрагенты (название, инн, контакт) VALUES ('Колесо-Дв', '2540123456', 'Игорь')")
        self.assertEqual(knowledge.найти("счёт от колесо-дв")[0]["название"], "Колесо-Дв")
        self.assertEqual(knowledge.найти("ИНН 2540123456")[0]["название"], "Колесо-Дв")
        self.assertIn("Игорь", knowledge.справка("колесо-дв"))

    def test_короткие_имена_не_цепляются_за_чужие_слова(self):
        knowledge.добавить("другое", "ТО", "", "техобслуживание")
        self.assertEqual(knowledge.найти("потолок"), [])

    def test_справочник_правка_удаление_и_ошибки(self):
        з = knowledge.добавить("контрагент", "ООО Ромашка", "ромашка", "")
        with self.assertRaises(ValueError):
            knowledge.добавить("контрагент", "ооо ромашка")
        with self.assertRaises(ValueError):
            knowledge.добавить("плохой", "Что-то")
        self.assertEqual(knowledge.изменить(з["id"], "контрагент", "ООО Ромашка", "ромашка, ромашки", "оплата 10 дней")["сведения"], "оплата 10 дней")
        self.assertTrue(knowledge.удалить(з["id"]))
        self.assertIsNone(knowledge.изменить(з["id"], "контрагент", "X"))
