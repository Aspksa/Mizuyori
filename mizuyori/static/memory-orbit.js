"use strict";

{
  const панель = $("память-круг"), граф = $("экран-мозги"), поле = $("орбита-поле");
  const кнопкаКруга = $("память-режим-круг"), кнопкаГрафа = $("память-режим-граф");
  const точки = $("орбита-узлы"), линии = $("орбита-нити"), риски = $("орбита-риски");
  const спутники = $("орбита-спутники");
  const заголовок = $("орбита-раздел"), статус = $("орбита-статус"), записи = $("орбита-записи");
  const svgNS = "http://www.w3.org/2000/svg";
  let выбран = "", версияРаздела = 0, версияСводки = 0, обновление = 0;
  let разделы = [];
  const кнопки = new Map(), ветви = new Map();

  function svg(метка, атрибуты) {
    const элемент = document.createElementNS(svgNS, метка);
    for (const [ключ, значение] of Object.entries(атрибуты)) элемент.setAttribute(ключ, значение);
    return элемент;
  }
  const позиция = (угол, радиус) => [220 + Math.cos(угол) * радиус, 220 + Math.sin(угол) * радиус];

  for (let i = 0; i < 60; i++) {
    const угол = i * Math.PI / 30;
    const [x1, y1] = позиция(угол, 158), [x2, y2] = позиция(угол, i % 5 === 0 ? 168 : 162);
    риски.append(svg("line", { x1, y1, x2, y2, class: i % 5 === 0 ? "орбита-риска крупная" : "орбита-риска" }));
  }

  function режим(круг) {
    панель.hidden = !круг;
    граф.hidden = круг;
    кнопкаКруга.setAttribute("aria-pressed", String(круг));
    кнопкаГрафа.setAttribute("aria-pressed", String(!круг));
    document.dispatchEvent(new CustomEvent("mizuyori:визуализация"));
    if (круг) свежее();
  }
  кнопкаКруга.addEventListener("click", () => режим(true));
  кнопкаГрафа.addEventListener("click", () => режим(false));

  function выделить() {
    for (const [ключ, кнопка] of кнопки) {
      кнопка.setAttribute("aria-pressed", String(ключ === выбран));
      ветви.get(ключ).classList.toggle("выбрана", ключ === выбран);
    }
  }

  function нарисовать() {
    точки.replaceChildren(); линии.replaceChildren();
    кнопки.clear(); ветви.clear();
    разделы.forEach((р, i) => {
      const угол = i * 2 * Math.PI / разделы.length - Math.PI / 2;
      const [x, y] = позиция(угол, 145);
      const [a, b] = позиция(угол, 59);
      const линия = svg("path", { class: "орбита-нить" + (р.ключ === "чат" ? " орбита-нить-чата" : ""),
                                 d: `M ${a} ${b} L ${x} ${y}` });
      линия.style.setProperty("--узел-цвет", р.цвет);
      линии.append(линия);
      const кнопка = создать("button", { type: "button", класс: "орбита-узел", "aria-pressed": "false",
        "aria-label": `${р.имя}: ${р.число}`, onclick: () => показатьРаздел(р) },
        создать("span", { класс: "орбита-значок", текст: р.значок, "aria-hidden": "true" }),
        создать("span", { класс: "орбита-метка", текст: р.имя }),
        создать("span", { класс: "орбита-число", текст: р.число.toLocaleString("ru-RU") }));
      кнопка.style.left = `${x / 4.4}%`; кнопка.style.top = `${y / 4.4}%`;
      кнопка.style.setProperty("--узел-цвет", р.цвет);
      точки.append(кнопка);
      кнопки.set(р.ключ, кнопка); ветви.set(р.ключ, линия);
    });
    выделить();
  }

  function нарисоватьЗаписи(р, данные) {
    спутники.replaceChildren();
    const список = данные.slice(0, 6);
    const угол = разделы.indexOf(р) * 2 * Math.PI / разделы.length - Math.PI / 2;
    const [a, b] = позиция(угол, 153);
    список.forEach((з, i) => {
      const отступ = (i - (список.length - 1) / 2) * .19;
      const [x, y] = позиция(угол + отступ, 185 + (i % 2) * 4);
      const группа = svg("g", { class: "орбита-спутник" });
      группа.style.setProperty("--узел-цвет", р.цвет);
      const подпись = svg("title", {});
      подпись.textContent = з.текст;
      группа.append(подпись, svg("path", { d: `M ${a} ${b} L ${x} ${y}` }),
        svg("circle", { cx: x, cy: y, r: 3 }));
      спутники.append(группа);
    });
  }

  async function показатьРаздел(р, тихо = false) {
    if (выбран !== р.ключ) спутники.replaceChildren();
    выбран = р.ключ;
    выделить();
    const номер = ++версияРаздела;
    заголовок.textContent = р.имя;
    if (!тихо) {
      записи.hidden = true;
      статус.textContent = "Загружаю записи…";
    }
    try {
      const ответ = await запрос(`/api/memory-ring/${encodeURIComponent(р.ключ)}?n=12`);
      if (номер !== версияРаздела) return;
      записи.replaceChildren(...ответ.записи.map((з) => создать("li", { текст: з.текст })));
      записи.hidden = !ответ.записи.length;
      нарисоватьЗаписи(р, ответ.записи);
      статус.textContent = ответ.записи.length
        ? `Показано ${ответ.записи.length} из ${р.число.toLocaleString("ru-RU")}`
        : "В этом разделе пока нет записей.";
    } catch (e) {
      if (номер !== версияРаздела) return;
      спутники.replaceChildren();
      записи.hidden = true;
      статус.textContent = "Не удалось загрузить записи. Нажми «Обновить».";
    }
  }

  async function свежее(вручную = false) {
    if (панель.hidden || document.body.dataset.экран !== "главная") return;
    const номер = ++версияСводки;
    try {
      const ответ = await запрос("/api/memory-ring");
      if (номер !== версияСводки) return;
      const прежде = JSON.stringify(разделы);
      разделы = ответ.разделы;
      if (JSON.stringify(разделы) !== прежде) нарисовать();
      const р = разделы.find((з) => з.ключ === выбран);
      if (р) await показатьРаздел(р, !вручную);
      else статус.textContent = "Выбери раздел на кольце, чтобы посмотреть записи.";
    } catch (e) {
      if (номер !== версияСводки) return;
      статус.textContent = "Карта недоступна. Нажми «Обновить».";
    }
  }

  function вскоре() {
    clearTimeout(обновление);
    обновление = setTimeout(() => свежее(), 160);
  }
  $("орбита-обновить").addEventListener("click", () => свежее(true));
  document.addEventListener("mizuyori:экран", (событие) => {
    if (событие.detail === "главная") вскоре();
  });
  document.addEventListener("mizuyori:задачи", вскоре);
  document.addEventListener("mizuyori:чат-отправлено", () => поле.classList.add("обмен-чат"));
  document.addEventListener("mizuyori:чат-готов", () => {
    поле.classList.remove("обмен-чат");
    вскоре();
  });
}
