"""Веб-сервер: страница и API."""

import json
import logging
import platform
import re
from datetime import date
from html import escape
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import (__version__, ai, archive, audit, disk, documents, graph_tools, knowledge,
               memory, memory_plus, memory_ring, printing, putevoy, smeta, work)
from .config import (ВИД_ПО_УМОЛЧАНИЮ, ВНЕШНИЙ_ВИД, ИИ_ПО_УМОЛЧАНИЮ, МОЗГИ_ПО_УМОЛЧАНИЮ,
                     НеверныйВнешнийВид, атрибуты_html, проверить_внешний_вид, проверить_ии,
                     проверить_мозги, сохранить_настройки)

from .database import ТИПЫ_СУЩНОСТЕЙ, База, ключ_имени
from .paths import ПАПКА_СТАТИКИ, ФАЙЛ_НАСТРОЕК

журнал = logging.getLogger("mizuyori.сервер")


class ИзменениеНастроек(BaseModel):
    внешний_вид: dict


class Текст(BaseModel):
    текст: str = Field(max_length=20000)


class НоваяЗадача(BaseModel):
    текст: str = Field(max_length=2000)
    срок: str | None = None          # «ГГГГ-ММ-ДД» или нет
    список_id: int | None = None
    цель_id: int | None = None
    приоритет: str = "обычный"
    повтор: str = ""
    входящие: bool = False


class ИзменениеЗадачи(BaseModel):
    текст: str | None = Field(default=None, max_length=2000)
    готово: bool | None = None
    срок: str | None = None
    список_id: int | None = None
    цель_id: int | None = None
    приоритет: str | None = None
    повтор: str | None = None
    входящие: bool | None = None
    архив: bool | None = None


class НастройкиДел(BaseModel):
    первый_день: str = "понедельник"
    рабочие_дни: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])


class СписокЗадач(BaseModel):
    название: str | None = Field(default=None, max_length=60)
    цвет: str | None = None
    значок: str | None = None


# Цвета и значки для списков задач
ЦВЕТА_СПИСКОВ = {
    "красный": "#e5534b",
    "оранжевый": "#f0883e",
    "жёлтый": "#d4a72c",
    "зелёный": "#3fb950",
    "бирюзовый": "#2fb8ac",
    "синий": "#4c8ef7",
    "фиолетовый": "#a371f7",
    "розовый": "#db61a2",
    "серый": "#8b949e",
}
ЗНАЧКИ_СПИСКОВ = ["📋", "🏠", "💼", "🛒", "📚", "❤️", "⭐", "💡", "🔧", "🎮", "✈️", "🎵", "🐾", "🌿", "💰", "🎁"]


def _проверить_срок(срок: str | None) -> str | None:
    if срок is None or срок == "":
        return None
    try:
        return date.fromisoformat(срок).isoformat()
    except (TypeError, ValueError):
        raise StarletteHTTPException(400, "Неверная дата срока.")


def _непустой(текст: str | None, что: str) -> str:
    текст = (текст or "").strip()
    if not текст:
        raise StarletteHTTPException(400, f"{что} не может быть пустым.")
    return текст


def создать_приложение(настройки: dict, база: База, порт: int) -> FastAPI:
    app = FastAPI(title=настройки["имя"], version=__version__,
                  docs_url=None, redoc_url=None, openapi_url=None)

    # ---- Ошибки отдаются на русском ---------------------------------------

    @app.exception_handler(RequestValidationError)
    async def неверные_данные(request: Request, ошибка: RequestValidationError):
        return JSONResponse(status_code=422, content={"ошибка": "Неверные данные в запросе."})

    СТАНДАРТНЫЕ = {
        404: "Не найдено.",
        405: "Этот метод здесь не поддерживается.",
    }

    @app.exception_handler(StarletteHTTPException)
    async def http_ошибка(request: Request, ошибка: StarletteHTTPException):
        текст = ошибка.detail
        # Стандартные английские тексты заменяем русскими
        if not isinstance(текст, str) or текст.isascii():
            текст = СТАНДАРТНЫЕ.get(ошибка.status_code, f"Ошибка {ошибка.status_code}.")
        return JSONResponse(status_code=ошибка.status_code, content={"ошибка": текст})

    @app.exception_handler(Exception)
    async def внутренняя_ошибка(request: Request, ошибка: Exception):
        журнал.exception("Ошибка при обработке %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500,
                            content={"ошибка": "Внутренняя ошибка. Подробности в logs/mizuyori.log."})

    # ---- Страница -------------------------------------------------------

    @app.get("/", include_in_schema=False)
    def главная():
        # Тема подставляется сразу в HTML, чтобы страница не мигала другим цветом
        html = (ПАПКА_СТАТИКИ / "index.html").read_text(encoding="utf-8")
        html = (html.replace("{{атрибуты}}", атрибуты_html(настройки["внешний_вид"]))
                    .replace("{{имя}}", escape(настройки["имя"])))
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=ПАПКА_СТАТИКИ), name="static")

    # ---- API ------------------------------------------------------------

    @app.get("/api/status")
    def состояние():
        return {
            "имя": настройки["имя"],
            "версия": __version__,
            "python": platform.python_version(),
            "система": f"{platform.system()} {platform.release()}",
            "порт": порт,
            "база": str(база.файл),
        }

    @app.get("/api/settings")
    def получить_настройки():
        return {
            "внешний_вид": настройки["внешний_вид"],
            "по_умолчанию": ВИД_ПО_УМОЛЧАНИЮ,
            "описание": ВНЕШНИЙ_ВИД,
        }

    @app.put("/api/settings")
    def изменить_настройки(изменение: ИзменениеНастроек):
        try:
            новый = проверить_внешний_вид(изменение.внешний_вид, строго=True)
        except НеверныйВнешнийВид as ошибка:
            raise StarletteHTTPException(400, str(ошибка))
        изменено = [ВНЕШНИЙ_ВИД[к]["название"] for к in новый if новый[к] != настройки["внешний_вид"][к]]
        if изменено:
            настройки["внешний_вид"] = новый
            сохранить_настройки(ФАЙЛ_НАСТРОЕК, настройки)
            журнал.info("Внешний вид сохранён (изменено: %s).", ", ".join(изменено).lower())
        return получить_настройки()

    # ---- Чат ------------------------------------------------------------

    def _ии():
        return настройки["ии"]

    def _запомнить_замену(адрес: str, было: str, стало: str) -> None:
        н = настройки["ии"]
        if н.get("модель_эмбеддингов") == было:
            н["модель_эмбеддингов"] = стало
            сохранить_настройки(ФАЙЛ_НАСТРОЕК, настройки)
    ai.при_замене_модели = _запомнить_замену

    def _метка_ии() -> dict:
        н = _ии()
        return {"ии_подключён": ai.подключён(н), "модель": н["модель"] if ai.подключён(н) else ""}

    @app.get("/api/chat")
    def чат():
        return {"сообщения": база.сообщения(), **_метка_ии()}

    @app.get("/api/chat/last")
    def последнее_сообщение():
        """Номер последнего сообщения для синхронизации открытых вкладок."""
        сообщения_ = база.сообщения(1)
        return {"id": сообщения_[-1]["id"] if сообщения_ else 0}

    def _явное_подтверждение_сметы(номер: int) -> str:
        смета = smeta.по_номеру(база, номер)
        if not смета or not smeta.подтвердить(база, номер):
            return f"Смета №{номер} не найдена или больше не ждёт подтверждения."
        результат = smeta.записать_ремонт(база, смета)
        итог = documents.собрать(база, смета, настройки["документы"]["договор_от_рублей"])
        строки = [f"Смета №{номер} подтверждена.",
                  "Ремонт записан в историю машины." if результат else "Машина не найдена, запись о ремонте не добавлена."]
        строки += [f"- [{д['название']}](/api/work/files/document/{quote(д['файл'])})" for д in итог["документы"]]
        строки += [f"⚠ {е}" for е in итог["предупреждения"]]
        try:
            строки.extend(archive.принять_документы_сметы(база, смета, итог))
        except Exception:
            журнал.exception("Ошибка сохранения сметы в архив")
            строки.append("Черновики созданы, но не удалось положить их в архив.")
        return "\n\n".join(строки)

    @app.post("/api/chat")
    def написать(сообщение: Текст):
        """Ответ идёт потоком: строки JSON по одной на строку.
        {"вопрос": …} → {"кусок": "…"} × N → {"ответ": …}  (или {"ошибка": "…"})"""
        текст = _непустой(сообщение.текст, "Сообщение")
        вопрос = база.добавить_сообщение("пользователь", текст)
        н = dict(_ии())

        def строка(данные: dict) -> bytes:
            return (json.dumps(данные, ensure_ascii=False) + "\n").encode("utf-8")

        def поток():
            yield строка({"вопрос": вопрос})
            подтверждение = re.fullmatch(r"подтверждаю\s+смету\s+([0-9]{1,12})[.!]?", текст, re.IGNORECASE)
            if подтверждение:
                try:
                    ответ = _явное_подтверждение_сметы(int(подтверждение.group(1)))
                    yield строка({"ответ": база.добавить_сообщение("ии", ответ)})
                except Exception:
                    журнал.exception("Ошибка подтверждения сметы")
                    yield строка({"ошибка": "Не удалось полностью обработать смету. Проверьте историю ремонта и архив."})
                return
            if not ai.подключён(н):
                yield строка({"ответ": база.добавить_сообщение("ии", ai.ЗАГЛУШКА)})
                return
            # старые подсказки «ИИ не подключён» в память ИИ не берём
            история = [с for с in база.сообщения(max(н["история"], 1) + 10) if с["текст"] != ai.ЗАГЛУШКА]
            история = история[-max(н["история"], 1):]
            собрано = []
            try:
                контекст = memory.контекст_для_ответа(база, н, текст)
            except Exception:
                журнал.exception("Не удалось собрать память для ответа")
                контекст = {}
            try:
                for кусок in ai.ответ_потоком(история, н, настройки["имя"], контекст):
                    собрано.append(кусок)
                    yield строка({"кусок": кусок})
            except ai.ОшибкаИИ as ошибка:
                журнал.warning("ИИ не ответил: %s", ошибка)
                yield строка({"ошибка": str(ошибка)})
                return
            except Exception:
                журнал.exception("ИИ не смог ответить")
                yield строка({"ошибка": "Непредвиденная ошибка ИИ. Подробности в logs/mizuyori.log."})
                return
            мысль, ответ = ai.отделить_мысль(ai.убрать_размышления("".join(собрано)))
            yield строка({"ответ": база.добавить_сообщение("ии", ответ or "…", мысль)})

        return StreamingResponse(поток(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/chat/attach")
    async def вложение(request: Request, name: str = Query("файл", max_length=200)):
        """Файл в чат (сырые байты в теле): смета на ремонт → разбор по запросу."""
        данные = await request.body()
        if not данные:
            raise StarletteHTTPException(400, "Файл пустой.")
        н = dict(_ии())
        мой = база.добавить_сообщение("пользователь", f"📎 {name}")
        try:
            инфо = await run_in_threadpool(archive.опознать, база, н, name, данные)
            if инфо["вид"] not in ("Смета", "Коммерческое предложение", "Прочее"):
                ф = await run_in_threadpool(archive.принять_файл, база, н, name, данные)
                return {"вы": мой, "ответ": база.добавить_сообщение(
                    "ии", f"📎 Файл сохранён: {ф.get('путь') or name}")}
            if not ai.подключён(н):
                raise smeta.СметаНеЧитается("Чтобы разобрать смету, нужен подключённый ИИ (настройки проекта → ИИ).")
            с = await run_in_threadpool(smeta.принять, база, н, name, данные)
            текст = smeta.описание(с)
        except smeta.СметаНеЧитается as ошибка:
            текст = f"📎 {ошибка}"
        except Exception as ошибка:
            журнал.exception("Смета не разобралась")
            текст = f"📎 Не получилось разобрать «{name}»: {ошибка}"
        return {"вы": мой, "ответ": база.добавить_сообщение("ии", текст)}

    # ---- Память ИИ ----------------------------------------------------------

    class Факт(BaseModel):
        факт: str | None = Field(default=None, max_length=300)
        категория: str | None = None
        важность: int | None = Field(default=None, ge=1, le=5)

    def _проверить_категорию(категория: str | None) -> str | None:
        if категория is not None and категория not in ai.КАТЕГОРИИ:
            raise StarletteHTTPException(400, "Такой категории нет.")
        return категория

    @app.get("/api/memory")
    def память():
        return база.память()

    @app.get("/api/memory/categories")
    def категории_памяти():
        return ai.КАТЕГОРИИ

    @app.post("/api/memory", status_code=201)
    def запомнить(факт: Факт):
        новый = база.запомнить(_непустой(факт.факт, "Факт"), None,
                               _проверить_категорию(факт.категория) or "другое", факт.важность or 3,
                               уверенность=1.0)
        if новый is None:
            raise StarletteHTTPException(400, "Такой факт уже есть в памяти.")
        return новый

    @app.patch("/api/memory/{fact_id}")
    def изменить_факт(fact_id: int, факт: Факт):
        поля = {}
        if факт.факт is not None:
            поля["факт"] = _непустой(факт.факт, "Факт")
        if факт.категория is not None:
            поля["категория"] = _проверить_категорию(факт.категория)
        if факт.важность is not None:
            поля["важность"] = факт.важность
        изменённый = база.изменить_факт(fact_id, поля)
        if изменённый is None:
            raise StarletteHTTPException(404, "Такого факта нет.")
        return изменённый

    # ---- Понимание: сущности, связи, цели --------------------------------------

    class Сущность(BaseModel):
        имя: str | None = Field(default=None, max_length=80)
        тип: str | None = None
        описание: str | None = Field(default=None, max_length=300)
        причина: str | None = Field(default=None, max_length=300)
        статус: str | None = None

    @app.get("/api/knowledge")
    def знания():
        return {"сущности": база.сущности(), "отношения": база.отношения(), "типы": ТИПЫ_СУЩНОСТЕЙ}

    @app.get("/api/knowledge/entity/{entity_id}")
    def карточка_сущности(entity_id: int):
        с = база.сущность(entity_id)
        if not с:
            raise StarletteHTTPException(404, "Такой сущности нет.")
        все = {х["id"]: х for х in база.сущности()}
        отношения = база.отношения()
        связи = []
        for о in отношения:
            if о["от_id"] == entity_id and о["к_id"] in все:
                связи.append({"id": о["id"], "куда": "→", "отношение": о["отношение"], "сущность": все[о["к_id"]]})
            elif о["к_id"] == entity_id and о["от_id"] in все:
                связи.append({"id": о["id"], "куда": "←", "отношение": о["отношение"], "сущность": все[о["от_id"]]})
        текст_ключ = lambda т: ключ_имени(т)
        задачи = [з for з in база.задачи() if з.get("цель_id") == entity_id
                  or memory._упомянута(с, текст_ключ(з["текст"]), текст_ключ(з["текст"]).split())]
        заметки = [з for з in база.заметки() if memory._упомянута(с, текст_ключ(з["текст"]), текст_ключ(з["текст"]).split())]
        return {
            "сущность": с,
            "связи": связи,
            "факты": [ф for ф in база.память() if entity_id in ф.get("сущности", [])],
            "задачи": задачи[:20],
            "заметки": заметки[:10],
            # упоминания в чате — с учётом падежей («у мамы» → «Мама»)
            "сообщения": [м for м in reversed(база.сообщения(1000))
                          if memory._упомянута(с, текст_ключ(м["текст"]), текст_ключ(м["текст"]).split())][:5],
            "цепочка": [{"отношение": о, "сущность": ц} for о, ц in memory.цепочка_причин(база, entity_id, отношения, все)],
        }

    @app.patch("/api/knowledge/entity/{entity_id}")
    def изменить_сущность(entity_id: int, изменение: Сущность):
        поля = {к: з for к, з in изменение.model_dump().items() if з is not None}
        if "тип" in поля and поля["тип"] not in ТИПЫ_СУЩНОСТЕЙ:
            raise StarletteHTTPException(400, "Такого типа нет.")
        if "статус" in поля and поля["статус"] not in ("", "активна", "достигнута", "отменена"):
            raise StarletteHTTPException(400, "Неверный статус цели.")
        if "имя" in поля:
            поля["имя"] = _непустой(поля["имя"], "Имя")
        с = база.изменить_сущность(entity_id, поля)
        if not с:
            raise StarletteHTTPException(404, "Такой сущности нет.")
        return с

    @app.delete("/api/knowledge/entity/{entity_id}")
    def удалить_сущность(entity_id: int):
        if not база.удалить_сущность(entity_id):
            raise StarletteHTTPException(404, "Такой сущности нет.")
        журнал.info("Сущность удалена из понимания.")
        return {"удалено": entity_id}

    @app.delete("/api/knowledge/relation/{relation_id}")
    def удалить_связь(relation_id: int):
        if not база.удалить_отношение(relation_id):
            raise StarletteHTTPException(404, "Такой связи нет.")
        return {"удалено": relation_id}

    @app.get("/api/goals")
    def цели():
        return база.цели()

    class НоваяЦель(BaseModel):
        имя: str = Field(max_length=80)
        почему: str = Field(default="", max_length=300)

    @app.post("/api/goals", status_code=201)
    def новая_цель(цель: НоваяЦель):
        с = база.сущность_или_новая(_непустой(цель.имя, "Цель"), "цель")
        if с["тип"] != "цель":
            с = база.изменить_сущность(с["id"], {"тип": "цель", "статус": "активна"})
        if цель.почему.strip():
            с = база.изменить_сущность(с["id"], {"причина": цель.почему.strip()})
        return с

    @app.get("/api/memory/plus")
    def память_порядок():
        return {"подтверждение": memory_plus.нужно_подтверждение(база), "предложения": memory_plus.предложения(база),
                "архив": memory_plus.архив(база)}

    class Подтверждение(BaseModel):
        да: bool

    @app.put("/api/memory/confirmation")
    def память_подтверждение(п: Подтверждение):
        memory_plus.включить_подтверждение(база, п.да)
        audit.записать("память: спрашивать перед запоминанием", "включено" if п.да else "выключено")
        return {"подтверждение": п.да}

    @app.post("/api/memory/proposals/{proposal_id}/accept")
    def принять_в_память(proposal_id: int):
        итог = memory_plus.принять(база, proposal_id)
        if not итог:
            raise StarletteHTTPException(404, "Предложение уже решено или не найдено.")
        return итог

    @app.post("/api/memory/proposals/{proposal_id}/reject")
    def отклонить_в_память(proposal_id: int):
        итог = memory_plus.отклонить(база, proposal_id)
        if not итог:
            raise StarletteHTTPException(404, "Предложение уже решено или не найдено.")
        return итог

    @app.post("/api/memory/{fact_id}/restore")
    def вернуть_из_архива(fact_id: int):
        итог = memory_plus.восстановить(база, fact_id)
        if not итог:
            raise StarletteHTTPException(404, "Факта нет в архиве.")
        audit.записать("факт возвращён из архива", итог["факт"][:100])
        return итог

    @app.get("/api/memory/{fact_id}/history")
    def история_факта(fact_id: int):
        return {"версии": memory_plus.история_факта(база, fact_id)}

    @app.post("/api/memory/sleep")
    def навести_порядок():
        return memory_plus.сон(база, dict(_ии()))

    @app.get("/api/memory/working")
    def рабочая_память():
        сводка = база.сводка()
        return {"рабочая": база.прочитать("рабочая", {}), "сводка": сводка["текст"] if сводка else ""}

    @app.delete("/api/memory/working")
    def очистить_рабочую():
        база.очистить_разговор()
        return {"очищено": True}

    @app.delete("/api/memory/{fact_id}")
    def забыть(fact_id: int):
        if not база.забыть(fact_id):
            raise StarletteHTTPException(404, "Такого факта нет.")
        журнал.info("Факт удалён из памяти ИИ.")
        return {"удалено": fact_id}

    @app.delete("/api/memory")
    def забыть_всё():
        база.забыть_всё()
        журнал.info("Память ИИ очищена.")
        return {"очищено": True}

    @app.delete("/api/chat")
    def очистить_чат():
        база.очистить_чат()
        база.очистить_разговор()
        журнал.info("Чат очищен.")
        return {"очищено": True}

    # ---- ИИ: настройки cloud.ru --------------------------------------------
    # Ключ на страницу не отдаётся целиком — только последние 4 знака.

    def _для_страницы() -> dict:
        н = _ии()
        ключ = н["ключ"]
        return {
            **{к: з for к, з in н.items() if к != "ключ"},
            "есть_ключ": bool(ключ),
            "ключ_маска": f"••••{ключ[-4:]}" if len(ключ) > 8 else ("••••" if ключ else ""),
            "подключён": ai.подключён(н),
            "по_умолчанию": {к: з for к, з in ИИ_ПО_УМОЛЧАНИЮ.items() if к != "ключ"},
        }

    class ИзменениеИИ(BaseModel):
        ии: dict

    @app.get("/api/ai")
    def ии():
        return _для_страницы()

    @app.put("/api/ai")
    def изменить_ии(запрос_: ИзменениеИИ):
        новые = dict(запрос_.ии)
        if not новые.get("ключ"):
            новые.pop("ключ", None)           # пустое поле — оставить старый ключ
        if новые.pop("удалить_ключ", False):
            новые["ключ"] = ""
        try:
            проверено = проверить_ии({**_ии(), **новые}, строго=True)
        except НеверныйВнешнийВид as ошибка:
            raise StarletteHTTPException(400, str(ошибка))
        if проверено["включён"] and not (проверено["ключ"] and проверено["модель"]):
            raise StarletteHTTPException(400, "Чтобы включить ИИ, нужны ключ и модель.")
        настройки["ии"] = проверено
        сохранить_настройки(ФАЙЛ_НАСТРОЕК, настройки)
        журнал.info("Настройки ИИ сохранены (модель: %s, %s).", проверено["модель"] or "не выбрана",
                    "включён" if проверено["включён"] else "выключен")
        return _для_страницы()

    class ПроверкаКлюча(BaseModel):
        ключ: str | None = None
        адрес: str | None = None

    @app.post("/api/ai/models")
    def модели_ии(проверка: ПроверкаКлюча):
        """Список моделей по ключу — заодно проверка ключа. Пустой ключ — взять сохранённый."""
        ключ = (проверка.ключ or "").strip() or _ии()["ключ"]
        адрес = (проверка.адрес or "").strip() or _ии()["адрес"]
        try:
            модели = ai.список_моделей(адрес, ключ)
        except ai.ОшибкаИИ as ошибка:
            raise StarletteHTTPException(400, str(ошибка))
        журнал.info("Ключ cloud.ru работает, моделей: %s", len(модели))
        return {"модели": модели}

    @app.post("/api/ai/test")
    def проверить_ии_ответ():
        н = _ии()
        if not (н["ключ"] and н["модель"]):
            raise StarletteHTTPException(400, "Сначала сохраните ключ и модель.")
        try:
            return ai.проверить(н, настройки["имя"])
        except ai.ОшибкаИИ as ошибка:
            raise StarletteHTTPException(400, str(ошибка))

    # ---- Дела: задачи ---------------------------------------------------
    # Имена параметров в адресах — латиницей: кириллица в шаблоне пути не работает

    def _проверить_список(список_id: int | None) -> int | None:
        if список_id is not None and база.список(список_id) is None:
            raise StarletteHTTPException(400, "Такого списка нет.")
        return список_id

    def _проверить_цель(цель_id: int | None) -> int | None:
        if цель_id is not None:
            цель = база.сущность(цель_id)
            if not цель or цель["тип"] != "цель":
                raise StarletteHTTPException(400, "Такой цели нет.")
        return цель_id

    def _проверить_приоритет(приоритет: str | None) -> str:
        if приоритет not in ("срочный", "высокий", "обычный", "низкий"):
            raise StarletteHTTPException(400, "Неизвестный приоритет задачи.")
        return приоритет

    def _проверить_повтор(повтор: str | None) -> str:
        if повтор not in ("", "день", "будни", "неделя", "месяц"):
            raise StarletteHTTPException(400, "Неизвестный режим повторения.")
        return повтор

    @app.get("/api/tasks")
    def задачи(view: str = "active"):
        виды = {"active": "активные", "archive": "архив", "trash": "корзина", "all": "все"}
        if view not in виды:
            raise StarletteHTTPException(400, "Неизвестный вид задач.")
        return база.задачи(виды[view])

    @app.post("/api/tasks", status_code=201)
    def новая_задача(задача: НоваяЗадача):
        новая = база.добавить_задачу(
            _непустой(задача.текст, "Текст задачи"),
            срок=_проверить_срок(задача.срок),
            список_id=_проверить_список(задача.список_id),
            приоритет=_проверить_приоритет(задача.приоритет),
            повтор=_проверить_повтор(задача.повтор),
            входящие=задача.входящие,
        )
        if задача.цель_id is not None:
            новая = база.изменить_задачу(новая["id"], {"цель_id": _проверить_цель(задача.цель_id)})
        return новая

    @app.post("/api/tasks/link-goals")
    def привязать_к_целям():
        н = _ии()
        if not ai.подключён(н):
            raise StarletteHTTPException(400, "Нужен подключённый ИИ (настройки проекта → ИИ).")
        try:
            return memory.привязать_задачи_к_целям(база, н)
        except ai.ОшибкаИИ as ошибка:
            raise StarletteHTTPException(400, str(ошибка))

    @app.get("/api/tasks/settings")
    def настройки_дел():
        сохранено = база.прочитать("настройки_дел", {}) or {}
        return {"первый_день": сохранено.get("первый_день", "понедельник"),
                "рабочие_дни": сохранено.get("рабочие_дни", [1, 2, 3, 4, 5])}

    @app.put("/api/tasks/settings")
    def сохранить_настройки_дел(новые: НастройкиДел):
        if новые.первый_день not in ("понедельник", "воскресенье"):
            raise StarletteHTTPException(400, "Неделя может начинаться с понедельника или воскресенья.")
        рабочие = sorted(set(новые.рабочие_дни))
        if not рабочие or any(д < 1 or д > 7 for д in рабочие):
            raise StarletteHTTPException(400, "Выберите хотя бы один рабочий день.")
        итог = {"первый_день": новые.первый_день, "рабочие_дни": рабочие}
        база.записать("настройки_дел", итог)
        return итог

    @app.post("/api/tasks/archive-completed")
    def архивировать_выполненные():
        return {"архивировано": база.архивировать_выполненные()}

    @app.patch("/api/tasks/{task_id}")
    def изменить_задачу(task_id: int, изменение: ИзменениеЗадачи):
        # Меняем только те поля, что пришли в запросе (null у срока/списка — убрать)
        пришло = изменение.model_fields_set
        поля = {}
        if "текст" in пришло:
            поля["текст"] = _непустой(изменение.текст, "Текст задачи")
        if "готово" in пришло and изменение.готово is not None:
            поля["готово"] = изменение.готово
        if "срок" in пришло:
            поля["срок"] = _проверить_срок(изменение.срок)
        if "список_id" in пришло:
            поля["список_id"] = _проверить_список(изменение.список_id)
        if "цель_id" in пришло:
            поля["цель_id"] = _проверить_цель(изменение.цель_id)
        if "приоритет" in пришло and изменение.приоритет is not None:
            поля["приоритет"] = _проверить_приоритет(изменение.приоритет)
        if "повтор" in пришло and изменение.повтор is not None:
            поля["повтор"] = _проверить_повтор(изменение.повтор)
        if "входящие" in пришло and изменение.входящие is not None:
            поля["входящие"] = изменение.входящие
        if "архив" in пришло and изменение.архив is not None:
            поля["архив"] = изменение.архив
        задача = база.изменить_задачу(task_id, поля)
        if задача is None:
            raise StarletteHTTPException(404, "Такой задачи нет.")
        return задача

    @app.post("/api/tasks/{task_id}/restore")
    def восстановить_задачу(task_id: int):
        задача = база.восстановить_задачу(task_id)
        if задача is None:
            raise StarletteHTTPException(404, "Такой задачи нет.")
        return задача

    @app.delete("/api/tasks/{task_id}")
    def удалить_задачу(task_id: int, permanent: bool = False):
        if not база.удалить_задачу(task_id, навсегда=permanent):
            raise StarletteHTTPException(404, "Такой задачи нет.")
        return {"удалено": task_id}

    # ---- Дела: списки задач ---------------------------------------------

    def _проверить_оформление(список: СписокЗадач) -> dict:
        поля = {}
        if список.название is not None:
            поля["название"] = _непустой(список.название, "Название списка")
        if список.цвет is not None:
            if список.цвет not in ЦВЕТА_СПИСКОВ:
                raise StarletteHTTPException(400, "Такого цвета нет.")
            поля["цвет"] = список.цвет
        if список.значок is not None:
            if список.значок not in ЗНАЧКИ_СПИСКОВ:
                raise StarletteHTTPException(400, "Такого значка нет.")
            поля["значок"] = список.значок
        return поля

    @app.get("/api/lists")
    def списки():
        return {"списки": база.списки(), "цвета": ЦВЕТА_СПИСКОВ, "значки": ЗНАЧКИ_СПИСКОВ}

    @app.post("/api/lists", status_code=201)
    def новый_список(список: СписокЗадач):
        поля = _проверить_оформление(список)
        if "название" not in поля:
            raise StarletteHTTPException(400, "Название списка не может быть пустым.")
        return база.добавить_список(поля["название"], поля.get("цвет", "серый"), поля.get("значок", "📋"))

    @app.patch("/api/lists/{list_id}")
    def изменить_список(list_id: int, список: СписокЗадач):
        изменённый = база.изменить_список(list_id, _проверить_оформление(список))
        if изменённый is None:
            raise StarletteHTTPException(404, "Такого списка нет.")
        return изменённый

    @app.delete("/api/lists/{list_id}")
    def удалить_список(list_id: int):
        if not база.удалить_список(list_id):
            raise StarletteHTTPException(404, "Такого списка нет.")
        return {"удалено": list_id}

    # ---- Дела: заметки --------------------------------------------------

    @app.get("/api/notes")
    def заметки():
        return база.заметки()

    @app.post("/api/notes", status_code=201)
    def новая_заметка(заметка: Текст):
        return база.добавить_заметку(_непустой(заметка.текст, "Заметка"))

    @app.patch("/api/notes/{note_id}")
    def изменить_заметку(note_id: int, заметка: Текст):
        изменённая = база.изменить_заметку(note_id, _непустой(заметка.текст, "Заметка"))
        if изменённая is None:
            raise StarletteHTTPException(404, "Такой заметки нет.")
        return изменённая

    @app.delete("/api/notes/{note_id}")
    def удалить_заметку(note_id: int):
        if not база.удалить_заметку(note_id):
            raise StarletteHTTPException(404, "Такой заметки нет.")
        return {"удалено": note_id}

    # ---- Работа: сотрудники, автомобили, ГСМ, табель, записки, договоры ---------
    work.подключить(app, база)

    # ---- Функции без фоновой обработки ----------------------------------------
    audit.подключить(база)
    knowledge.подключить(база)
    printing.НАСТРОЙКИ = настройки["печать"]

    class ЗаписьСправочника(BaseModel):
        вид: str = Field("другое", max_length=20)
        название: str = Field(max_length=120)
        алиасы: str = Field("", max_length=300)
        сведения: str = Field("", max_length=600)

    def _справочник(действие):
        try:
            return действие()
        except ValueError as е:
            raise StarletteHTTPException(400, str(е))

    @app.get("/api/reference-book")
    def справочник_список():
        return {"записи": knowledge.список(), "живые": [{"вид": з["вид"], "название": з["название"], "сведения": з["сведения"]} for з in knowledge._живые()]}

    @app.post("/api/reference-book", status_code=201)
    def справочник_добавить(з: ЗаписьСправочника):
        return _справочник(lambda: knowledge.добавить(з.вид, з.название, з.алиасы, з.сведения))

    @app.put("/api/reference-book/{entry_id}")
    def справочник_изменить(entry_id: int, з: ЗаписьСправочника):
        итог = _справочник(lambda: knowledge.изменить(entry_id, з.вид, з.название, з.алиасы, з.сведения))
        if not итог:
            raise StarletteHTTPException(404, "Такой записи нет.")
        return итог

    @app.delete("/api/reference-book/{entry_id}")
    def справочник_удалить(entry_id: int):
        if not knowledge.удалить(entry_id):
            raise StarletteHTTPException(404, "Такой записи нет.")
        return {"удалено": entry_id}

    # ---- Сохранённые документы и ручная печать -------------------------------
    @app.get("/api/work-agents/putevoy/{name}", include_in_schema=False)  # старые ссылки в истории
    @app.get("/api/work/files/waybill/{name}")
    def готовый_путевой(name: str):
        файл = putevoy.ПАПКА_ГОТОВЫХ / Path(name).name
        if not файл.is_file():
            raise StarletteHTTPException(404, "Такого файла нет.")
        return FileResponse(файл, filename=файл.name)

    @app.get("/api/work-agents/doc/{name}", include_in_schema=False)  # старые ссылки в истории
    @app.get("/api/work/files/document/{name}")
    def готовый_документ(name: str):
        файл = documents.ПАПКА_ДОКУМЕНТОВ / Path(name).name
        if not файл.is_file():
            raise StarletteHTTPException(404, "Такого файла нет.")
        return FileResponse(файл, filename=файл.name)

    class ПечатьЗапрос(BaseModel):
        запрос: str = Field(max_length=200)

    @app.post("/api/work/files/print")
    def печать_путевого(з: ПечатьЗапрос):
        """Найти путевой лист по фамилии/машине и отправить на принтер (по явному запросу)."""
        найдено = printing.найти(_непустой(з.запрос, "Запрос"))
        if not найдено:
            raise StarletteHTTPException(404, "Подходящих путевых листов не нашлось.")
        if len(найдено) > 1:
            raise StarletteHTTPException(409, "Подходит несколько: " + "; ".join(printing.подпись(п) for п in найдено[:12]))
        printing.отправить_в_фоне(найдено)
        return {"файл": printing.подпись(найдено[0])}

    # ---- Архив: контрагенты → договоры → документы ------------------------------------------

    def _архив(действие):
        try:
            return действие()
        except archive.ОшибкаАрхива as ошибка:
            raise StarletteHTTPException(400, str(ошибка))

    class КонтрагентЗапрос(BaseModel):
        название: str = Field("", max_length=200)
        инн: str = Field("", max_length=12)
        кпп: str = Field("", max_length=9)
        адрес: str = Field("", max_length=300)
        телефон: str = Field("", max_length=60)
        email: str = Field("", max_length=120)
        контакт: str = Field("", max_length=200)
        банк: str = Field("", max_length=300)
        заметка: str = Field("", max_length=2000)

    class ФайлПравка(BaseModel):
        имя: str | None = Field(None, max_length=200)
        контрагент_id: int | None = None
        договор_id: int | None = None
        раздел: str | None = Field(None, max_length=60)
        вид: str | None = Field(None, max_length=60)
        номер: str | None = Field(None, max_length=60)
        дата: str | None = Field(None, max_length=10)
        сумма: float | str | None = None
        описание: str | None = Field(None, max_length=300)

    class ДоговорЗапрос(BaseModel):
        контрагент_id: int
        вид: str = Field("договор", max_length=20)
        номер: str = Field("", max_length=60)
        дата: str | None = Field(None, max_length=10)
        сумма: float | None = None
        предмет: str = Field("", max_length=500)

    class ЗакупкаЗапрос(BaseModel):
        статус: str = Field("", max_length=30)

    @app.get("/api/archive/tree")
    def архив_дерево():
        return archive.дерево(база)

    @app.get("/api/archive/contractors/{cid}")
    def архив_контрагент(cid: int):
        к = _архив(lambda: archive.контрагент(база, cid))
        return {"контрагент": к, "файлы": archive.файлы(база, контрагент_id=cid),
                "договоры": [{**д, "комплект": archive.комплект(база, д["id"])}
                             for д in work.список(база, "договоры") + work.список(база, "оферты") if д.get("контрагент_id") == cid]}

    @app.post("/api/archive/contractors", status_code=201)
    def архив_создать_контрагента(з: КонтрагентЗапрос):
        return _архив(lambda: archive.создать_контрагента(база, з.model_dump()))

    @app.put("/api/archive/contractors/{cid}")
    def архив_изменить_контрагента(cid: int, з: КонтрагентЗапрос):
        return _архив(lambda: archive.изменить_контрагента(база, cid, з.model_dump()))

    @app.delete("/api/archive/contractors/{cid}")
    def архив_удалить_контрагента(cid: int):
        _архив(lambda: archive.удалить_контрагента(база, cid))
        return {"удалено": cid}

    @app.post("/api/archive/dogovor", status_code=201)
    def архив_договор(з: ДоговорЗапрос):
        return _архив(lambda: archive.создать_договор(база, з.контрагент_id, з.вид, з.номер, з.дата, з.сумма, з.предмет))

    @app.get("/api/archive/files")
    def архив_файлы(kontragent: int | None = None, dogovor: int | None = None, inbox: bool = False, q: str = Query("", max_length=200)):
        if q.strip():
            return {"файлы": archive.искать(база, q, 40)}
        return {"файлы": archive.файлы(база, kontragent, dogovor, inbox)}

    @app.post("/api/archive/upload", status_code=201)
    async def архив_загрузка(request: Request, name: str = Query("файл", max_length=200), kontragent: int | None = None,
                             dogovor: int | None = None, razdel: str | None = Query(None, max_length=60),
                             rename: bool = True, folder: str = Query("", max_length=200)):
        данные = await request.body()
        н = dict(_ии())
        if name.lower().endswith(".zip") and not kontragent and not dogovor:
            список = await run_in_threadpool(lambda: _архив(lambda: archive.принять_архив(база, н, name, данные)))
            return {"архив": True, "файлов": len(список),
                    "результаты": [{"имя": х["имя"], "ок": х["ок"],
                                    **({"где": х["запись"]["где"], "новое_имя": х["запись"]["имя"], "вид": х["запись"]["вид"],
                                        "создан_контрагент": х["запись"]["создан_контрагент"], "создан_договор": х["запись"]["создан_договор"],
                                        "контрагент_найден": х["запись"]["контрагент_найден"]} if х["ок"] else {"ошибка": х["ошибка"]})}
                                   for х in список]}
        итог = await run_in_threadpool(lambda: _архив(lambda: archive.принять_файл(
            база, н, name, данные, kontragent, dogovor, razdel, None, rename, folder)))
        return итог

    @app.get("/api/archive/file/{fid}")
    def архив_скачать(fid: int, inline: bool = False):
        п = _архив(lambda: archive.путь_на_диске(база, fid))
        return FileResponse(п, filename=п.name, content_disposition_type="inline" if inline else "attachment")

    @app.patch("/api/archive/file/{fid}")
    def архив_править(fid: int, з: ФайлПравка):
        return _архив(lambda: archive.изменить_файл(база, fid, з.model_dump(exclude_unset=True)))

    @app.post("/api/archive/file/{fid}/rename-auto")
    def архив_имя_по_схеме(fid: int):
        return _архив(lambda: archive.переименовать_по_схеме(база, fid))

    @app.delete("/api/archive/file/{fid}")
    def архив_удалить_файл(fid: int, forever: bool = False):
        _архив(lambda: archive.удалить_файл(база, fid, forever))
        return {"удалено": fid, "в_корзине": not forever}

    @app.get("/api/archive/trash")
    def архив_корзина():
        return {"файлы": archive.корзина(база), "хранить_дней": archive.ХРАНИТЬ_В_КОРЗИНЕ_ДНЕЙ}

    @app.post("/api/archive/file/{fid}/restore")
    def архив_восстановить(fid: int):
        return _архив(lambda: archive.восстановить_файл(база, fid))

    @app.post("/api/archive/trash/empty")
    def архив_очистить_корзину():
        return {"убрано": archive.очистить_корзину(база, 0)}

    @app.get("/api/archive/file/{fid}/versions")
    def архив_версии(fid: int):
        return {"версии": _архив(lambda: archive.версии(база, fid))}

    @app.post("/api/archive/file/{fid}/version", status_code=201)
    async def архив_новая_версия(fid: int, request: Request, name: str = Query("файл", max_length=200)):
        данные = await request.body()
        н = dict(_ии())
        return await run_in_threadpool(lambda: _архив(lambda: archive.новая_версия(база, н, fid, name, данные)))

    @app.get("/api/archive/version/{vid}")
    def архив_скачать_версию(vid: int):
        п = _архив(lambda: archive.путь_версии(база, vid))
        return FileResponse(п, filename=п.name)

    @app.post("/api/archive/file/{fid}/restore-version/{vid}")
    def архив_вернуть_версию(fid: int, vid: int):
        н = dict(_ии())
        return _архив(lambda: archive.вернуть_версию(база, н, fid, vid))

    @app.get("/api/disk/summary")
    def диск_сводка():
        disk.уход_в_фоне(база)
        return {**archive.сводка(база), "копии": disk.копии()[:5], "проверка": disk.проверка(база)}

    @app.post("/api/disk/backup", status_code=201)
    async def диск_копия():
        return await run_in_threadpool(lambda: disk.резервная_копия(база))

    @app.get("/api/disk/backup/{имя}")
    def диск_скачать_копию(имя: str):
        п = _архив(lambda: disk.путь_копии(имя))
        return FileResponse(п, filename=п.name)

    @app.post("/api/archive/sort-inbox")
    def архив_разобрать_входящие():
        n = archive.разобрать_входящие(база, dict(_ии()))
        return {"разложено": n}

    @app.get("/api/archive/procurement/{did}")
    def архив_комплект(did: int):
        return _архив(lambda: archive.комплект(база, did))

    @app.get("/api/archive/procurement/{did}/zip")
    def архив_комплект_zip(did: int):
        from fastapi.responses import Response
        from urllib.parse import quote
        имя, данные = _архив(lambda: archive.комплект_zip(база, did))
        return Response(данные, media_type="application/zip",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(имя)}"})

    @app.post("/api/archive/procurement/{did}")
    def архив_статус_закупки(did: int, з: ЗакупкаЗапрос):
        return _архив(lambda: archive.задать_закупку(база, did, з.статус))

    @app.get("/api/memory-ring")
    def кольцо_памяти():
        return {"разделы": memory_ring.сводка(база)}

    @app.get("/api/memory-ring-graph")
    def граф_памяти():
        return memory_ring.граф(база)

    @app.get("/api/memory-ring/{key}")
    def раздел_памяти(key: str, q: str = Query("", max_length=100), n: int = Query(60, ge=1, le=200)):
        результат = memory_ring.раздел(база, key, n, q)
        if not результат:
            raise StarletteHTTPException(404, "Такого раздела нет.")
        return результат

    # ---- Мозги -----------------------------------------------------------
    # Всё, что знает Mizuyori, одним запросом: из этого сайт строит граф.

    @app.get("/api/brain")
    def мозги():
        return {
            "имя": настройки["имя"],
            "задачи": база.задачи(),
            "списки": база.списки(),
            "цвета": ЦВЕТА_СПИСКОВ,
            "заметки": база.заметки(),
            "сообщения": база.сообщения(500),
            "память": база.память(),
            "рабочая": база.прочитать("рабочая", {}),
            "сущности": база.сущности(),
            "отношения": база.отношения(),
            "настройки": настройки["мозги"],
            "по_умолчанию": МОЗГИ_ПО_УМОЛЧАНИЮ,
        }

    # Смысловые связи: эмбеддинги cloud.ru → похожесть по косинусу.
    # Вектора считаются один раз и хранятся в базе; пересчёт — только изменённых текстов.
    def _тексты_узлов(узлы: list[str] | None) -> dict[str, str]:
        if узлы is None:
            тексты = {f"з{з['id']}": з["текст"] for з in база.задачи()}
            тексты.update((f"н{з['id']}", з["текст"][:4000]) for з in база.заметки())
            тексты.update((f"п{ф['id']}", ф["факт"]) for ф in база.память())
            тексты.update((f"е{с['id']}", f"{с['имя']} ({с['тип']}): {с['описание']} {с['причина']}".strip())
                          for с in база.сущности())
            return тексты

        запросы = {
            "з": ("задачи", "текст", "удалено IS NULL AND архив = 0"),
            "н": ("заметки", "substr(текст, 1, 4000)", "1"),
            "п": ("память", "факт", "состояние = 'активен'"),
            "е": ("сущности", "имя || ' (' || тип || '): ' || описание || ' ' || причина", "1"),
        }
        тексты = {}
        with база.соединение() as связь:
            for префикс, (таблица, текст, условие) in запросы.items():
                номера = [int(ключ[1:]) for ключ in узлы if ключ.startswith(префикс)]
                if номера:
                    места = ",".join("?" for _ in номера)
                    строки = связь.execute(f"SELECT id, {текст} FROM {таблица} WHERE {условие} AND id IN ({места})",
                                            номера)
                    тексты.update((f"{префикс}{номер}", значение.strip() if префикс == "е" else значение)
                                  for номер, значение in строки)
        return {ключ: тексты[ключ] for ключ in узлы if ключ in тексты}

    @app.get("/api/brain/links")
    def смысловые_связи(порог: float = Query(0.75, alias="threshold"), соседей: int = Query(3, alias="k"),
                        узлы: list[str] | None = Query(None, alias="node", max_length=80)):
        import numpy as np

        if узлы is not None and any(not re.fullmatch(r"[знпе][0-9]{1,18}", ключ) for ключ in узлы):
            raise StarletteHTTPException(400, "Неверный ключ узла.")
        н = _ии()
        модель = н["модель_эмбеддингов"]
        if not н["ключ"]:
            return {"доступно": False, "причина": "Нужен ключ cloud.ru (настройки проекта → ИИ)."}
        if not модель:
            return {"доступно": False, "причина": "Выберите модель для связей (настройки проекта → ИИ)."}

        тексты = _тексты_узлов(узлы)
        if len(тексты) < 2:
            return {"доступно": True, "связи": [], "модель": модель, "новых": 0}
        try:
            ключи, матрица, новых = memory.обеспечить_вектора(база, н, тексты, только_указанные=узлы is not None)
        except ai.ОшибкаИИ as ошибка:
            return {"доступно": False, "причина": str(ошибка)}
        if новых:
            журнал.info("Смысловые вектора посчитаны: %s", новых)
        if узлы is None:
            база.убрать_лишние_вектора(set(тексты))

        соседей = max(1, min(соседей, 10))
        пары = {}
        # Порции строк ограничивают память при полном расчёте графа.
        for начало in range(0, len(ключи), 128):
            похожесть = матрица[начало:начало + 128] @ матрица.T
            for смещение, строка in enumerate(похожесть):
                i = начало + смещение
                строка[i] = -np.inf
                for j in np.argsort(-строка)[:соседей]:
                    п = float(строка[j])
                    if i == j or п < порог:
                        break
                    а, б = sorted((ключи[i], ключи[int(j)]))
                    пары[(а, б)] = round(п, 3)
        связи = [{"а": а, "б": б, "похожесть": п} for (а, б), п in sorted(пары.items(), key=lambda x: -x[1])]
        return {"доступно": True, "связи": связи, "модель": модель, "новых": новых}

    # Функции графа: путь между точками, проверка, предложения связей.
    @app.get("/api/brain/path")
    def мозги_путь(а: str = Query("", alias="a"), б: str = Query("", alias="b")):
        return graph_tools.путь(база, а, б)

    @app.get("/api/brain/audit")
    def мозги_проверка():
        return graph_tools.аудит(база)

    @app.get("/api/brain/suggest")
    def мозги_предложения():
        return graph_tools.предложить_связи(база, _ии())

    class ДействиеГрафа(BaseModel):
        действие: str
        а: str = ""
        б: str = ""
        отношение: str = "связано с"

    @app.post("/api/brain/apply")
    def мозги_применить(д: ДействиеГрафа):
        try:
            return graph_tools.применить(база, д.действие, д.а, д.б, д.отношение)
        except ValueError as ошибка:
            return JSONResponse({"ошибка": str(ошибка)}, status_code=400)

    class НастройкиМозгов(BaseModel):
        мозги: dict

    @app.put("/api/brain/settings")
    def сохранить_мозги(запрос_: НастройкиМозгов):
        try:
            новые = проверить_мозги(запрос_.мозги, строго=True)
        except НеверныйВнешнийВид as ошибка:
            raise StarletteHTTPException(400, str(ошибка))
        настройки["мозги"] = новые
        сохранить_настройки(ФАЙЛ_НАСТРОЕК, настройки)
        журнал.info("Настройки мозгов сохранены.")
        return новые

    return app
