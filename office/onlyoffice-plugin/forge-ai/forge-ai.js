/* Forge AI panel for ONLYOFFICE spreadsheets (no build step, no external URLs).
 *
 * Talks to Forge over a same-origin WebSocket (<FORGE_BASE>/livesheet/ws, signed in by the Nextcloud cookies).
 * Forge sends {type:"tool", id, name, args}; the panel runs it in the editor with window.Asc.plugin.callCommand and
 * the documented Api builder, and answers {type:"result", id, ok, data|error}. Values and formulas travel as data
 * in Asc.scope; nothing received is ever evaluated as code. Edits made through callCommand are ordinary edits in
 * the co-editing session, so every co-editor sees them live.
 */
(function (window) {
  "use strict";

  var I18N = {
    en: {
      connecting: "Connecting to Forge…", connected: "Connected as {0}", offline: "Not connected. Retrying…", refused: "Sign in to Nextcloud to use Forge AI.",
      placeholder: "Ask or delegate a task in this sheet…", send: "Send", stop: "Stop", follow: "Follow the AI", delivered: "Done", changed: "Changed ranges",
      undoAll: "Undo all", dismiss: "Dismiss", undone: "All changes were undone.", undoFailed: "Undo failed: {0}", stopped: "Stopped.",
      list: "Looking at the sheets", used_range: "Finding the data", read: "Reading {0}", write: "Writing {0}", formula: "Adding formulas to {0}",
      insert_rows: "Inserting rows", delete_rows: "Deleting rows", highlight: "Highlighting {0}", nothing: "No cells were changed."
    },
    fa: {
      connecting: "در حال اتصال به فورج…", connected: "متصل به عنوان {0}", offline: "اتصال برقرار نیست. تلاش دوباره…", refused: "برای استفاده از هوش مصنوعی فورج وارد نکست‌کلاد شوید.",
      placeholder: "سؤالی بپرسید یا کاری را در این برگه بسپارید…", send: "ارسال", stop: "توقف", follow: "دنبال کردن هوش مصنوعی", delivered: "انجام شد", changed: "محدوده‌های تغییرکرده",
      undoAll: "بازگرداندن همه", dismiss: "بستن", undone: "همه تغییرات بازگردانده شد.", undoFailed: "بازگرداندن ناموفق بود: {0}", stopped: "متوقف شد.",
      list: "بررسی برگه‌ها", used_range: "یافتن داده‌ها", read: "خواندن {0}", write: "نوشتن در {0}", formula: "افزودن فرمول به {0}",
      insert_rows: "درج سطر", delete_rows: "حذف سطر", highlight: "برجسته‌سازی {0}", nothing: "هیچ خانه‌ای تغییر نکرد."
    },
    ar: {
      connecting: "جارٍ الاتصال بفورج…", connected: "متصل باسم {0}", offline: "غير متصل. إعادة المحاولة…", refused: "سجّل الدخول إلى نكست كلاود لاستخدام ذكاء فورج.",
      placeholder: "اسأل أو كلّف بمهمة في هذا الجدول…", send: "إرسال", stop: "إيقاف", follow: "متابعة الذكاء", delivered: "تم", changed: "النطاقات المعدّلة",
      undoAll: "تراجع عن الكل", dismiss: "إغلاق", undone: "تم التراجع عن كل التغييرات.", undoFailed: "فشل التراجع: {0}", stopped: "تم الإيقاف.",
      list: "استعراض الأوراق", used_range: "البحث عن البيانات", read: "قراءة {0}", write: "الكتابة في {0}", formula: "إضافة صيغ إلى {0}",
      insert_rows: "إدراج صفوف", delete_rows: "حذف صفوف", highlight: "تمييز {0}", nothing: "لم تتغير أي خلية."
    }
  };
  var lang = "en";
  function t(key, arg) {
    var s = (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;
    return arg === undefined ? s : s.replace("{0}", String(arg));
  }

  // ---------- editor commands (run inside the editor by callCommand; they see only Asc.scope) ----------

  var CMD = {
    list: function () {
      var sh = Api.GetSheets(), out = [];
      for (var i = 0; i < sh.length; i++) out.push(sh[i].GetName());
      return JSON.stringify({ ok: true, data: { sheets: out, active: Api.GetActiveSheet().GetName() } });
    },
    used_range: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      return JSON.stringify({ ok: true, data: { sheet: ws.GetName(), address: ws.GetUsedRange().GetAddress(false, false) } });
    },
    read: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      var values = [], formulas = [];
      for (var r = d.r1; r <= d.r2; r++) {
        var row = [];
        for (var c = d.c1; c <= d.c2; c++) {
          var cell = ws.GetRangeByNumber(r - 1, c - 1), f = cell.GetFormula();
          row.push(cell.GetValue());
          if (typeof f === "string" && f.charAt(0) === "=") formulas.push([r - d.r1, c - d.c1, f]);
        }
        values.push(row);
      }
      return JSON.stringify({ ok: true, data: { values: values, formulas: formulas } });
    },
    snapshot: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      var cells = [];
      for (var r = d.r1; r <= d.r2; r++) {
        var row = [];
        for (var c = d.c1; c <= d.c2; c++) {
          var cell = ws.GetRangeByNumber(r - 1, c - 1), f = cell.GetFormula();
          row.push(typeof f === "string" && f.charAt(0) === "=" ? { f: f } : { v: cell.GetValue() });
        }
        cells.push(row);
      }
      return JSON.stringify({ ok: true, data: { cells: cells } });
    },
    write: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      for (var i = 0; i < d.data.length; i++)
        for (var j = 0; j < d.data[i].length; j++) {
          var v = d.data[i][j];
          ws.GetRangeByNumber(d.r1 - 1 + i, d.c1 - 1 + j).SetValue(v === null ? "" : v);
        }
      return JSON.stringify({ ok: true, data: {} });
    },
    formula: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      for (var i = 0; i < d.data.length; i++)
        for (var j = 0; j < d.data[i].length; j++) ws.GetRangeByNumber(d.r1 - 1 + i, d.c1 - 1 + j).SetFormula(d.data[i][j]);
      return JSON.stringify({ ok: true, data: {} });
    },
    restore: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      for (var i = 0; i < d.cells.length; i++)
        for (var j = 0; j < d.cells[i].length; j++) {
          var x = d.cells[i][j], cell = ws.GetRangeByNumber(d.r1 - 1 + i, d.c1 - 1 + j);
          if (x && typeof x.f === "string") cell.SetFormula(x.f);
          else cell.SetValue(x && x.v !== null && x.v !== undefined ? x.v : "");
        }
      return JSON.stringify({ ok: true, data: {} });
    },
    insert_rows: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      var ref = d.row + ":" + (d.row + d.count - 1);
      (ws.GetRows ? ws.GetRows(ref) : ws.GetRange(ref)).Insert("down");
      return JSON.stringify({ ok: true, data: {} });
    },
    delete_rows: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      var ref = d.row + ":" + (d.row + d.count - 1);
      (ws.GetRows ? ws.GetRows(ref) : ws.GetRange(ref)).Delete("up");
      return JSON.stringify({ ok: true, data: {} });
    },
    highlight: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: false, error: "no sheet named " + d.sheet });
      var rgb = { yellow: [255, 242, 153], green: [198, 239, 206], red: [255, 199, 206], blue: [189, 215, 238] }[d.color] || [255, 242, 153];
      var prior = [];
      for (var r = d.r1; r <= d.r2; r++) {
        var row = [];
        for (var c = d.c1; c <= d.c2; c++) {
          var cell = ws.GetRangeByNumber(r - 1, c - 1), was = null;
          try {
            var fc = cell.GetFillColor ? cell.GetFillColor() : null;
            if (fc && typeof fc === "object" && fc.GetRGB) was = fc.GetRGB();
          } catch (e) { was = null; }
          row.push(was);
          cell.SetFillColor(Api.CreateColorFromRGB(rgb[0], rgb[1], rgb[2]));
        }
        prior.push(row);
      }
      return JSON.stringify({ ok: true, data: { prior: prior } });
    },
    unhighlight: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: true, data: {} });
      for (var i = 0; i < d.prior.length; i++)
        for (var j = 0; j < d.prior[i].length; j++) {
          var cell = ws.GetRangeByNumber(d.r1 - 1 + i, d.c1 - 1 + j), p = d.prior[i][j];
          if (typeof p === "number") cell.SetFillColor(Api.CreateColorFromRGB((p >> 16) & 255, (p >> 8) & 255, p & 255));
          else cell.SetFillColor("No Fill");
        }
      return JSON.stringify({ ok: true, data: {} });
    },
    select: function () {
      var d = Asc.scope.d, ws = d.sheet ? Api.GetSheet(d.sheet) : Api.GetActiveSheet();
      if (!ws) return JSON.stringify({ ok: true, data: {} });
      ws.SetActive();
      ws.GetRange(d.a1).Select();
      return JSON.stringify({ ok: true, data: {} });
    }
  };

  // one command at a time (Asc.scope is shared)
  var chain = Promise.resolve();
  function run(name, args) {
    var fn = CMD[name];
    if (!fn) return Promise.resolve({ ok: false, error: "unknown operation " + name });
    var p = chain.then(function () {
      return new Promise(function (resolve) {
        window.Asc.scope.d = args || {};
        window.Asc.plugin.callCommand(fn, false, name !== "read" && name !== "snapshot" && name !== "list" && name !== "used_range" && name !== "select", function (res) {
          try { resolve(typeof res === "string" ? JSON.parse(res) : { ok: false, error: "no answer from the editor" }); }
          catch (e) { resolve({ ok: false, error: "bad answer from the editor" }); }
        });
      });
    });
    chain = p.catch(function () {});
    return p;
  }

  // ---------- panel ----------

  var ws = null, retry = 0, highlights = [], stepsEl = null, botEl = null, busy = false;
  var $ = function (id) { return document.getElementById(id); };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function scroll() { var l = $("log"); l.scrollTop = l.scrollHeight; }
  function setBusy(b) { busy = b; $("stop").hidden = !b; }
  function status(text) { $("status").textContent = text; }

  function stepLabel(name, args) {
    var where = args && args.label ? args.label : "";
    return t(name, where);
  }
  function addStep(name, args) {
    if (!stepsEl) { stepsEl = el("ul", "steps"); $("log").appendChild(stepsEl); botEl = null; }
    var li = el("li", "run");
    li.appendChild(el("span", "ic", "◌"));
    li.appendChild(el("span", "", stepLabel(name, args)));
    stepsEl.appendChild(li);
    scroll();
    return li;
  }
  function finishStep(li, ok) {
    li.className = ok ? "" : "err";
    li.firstChild.textContent = ok ? "✓" : "✕";
  }
  function addText(text) {
    if (!botEl) { botEl = el("div", "msg bot", ""); $("log").appendChild(botEl); stepsEl = null; }
    botEl.textContent += text;
    scroll();
  }

  function where(a) { return { sheet: a.sheet, a1: a.a1, r1: a.r1, c1: a.c1, r2: a.r2, c2: a.c2, label: a.label }; }

  async function onTool(m) {
    var li = m.quiet ? null : addStep(m.name, m.args);
    var follow = $("follow").checked && !m.quiet && m.args && m.args.a1;
    if (follow) await run("select", where(m.args));
    var res = await run(m.name, m.args);
    // cells the AI changed stay highlighted until the delivery is dismissed or undone
    if (res.ok && (m.name === "write" || m.name === "formula") && !m.quiet) {
      var h = await run("highlight", Object.assign(where(m.args), { color: "yellow" }));
      if (h.ok) highlights.push(Object.assign(where(m.args), { prior: h.data.prior }));
    }
    if (res.ok && m.name === "highlight") highlights.push(Object.assign(where(m.args), { prior: res.data.prior }));
    if (li) finishStep(li, res.ok);
    send({ type: "result", id: m.id, ok: !!res.ok, data: res.data, error: res.error });
  }

  async function clearHighlights() {
    var list = highlights.splice(0).reverse();
    for (var i = 0; i < list.length; i++) await run("unhighlight", list[i]);
  }

  function showDelivery(m) {
    $("d-summary").textContent = m.summary || (m.aborted ? t("stopped") : "");
    var ul = $("d-changes");
    while (ul.firstChild) ul.removeChild(ul.firstChild);
    (m.changes || []).forEach(function (label) {
      var li = el("li"), a = el("a", "", label);
      a.addEventListener("click", function () {
        var parts = /^(?:'?(.*?)'?!)?([A-Z]+\d+(?::[A-Z]+\d+)?)/.exec(label);
        if (parts) run("select", { sheet: parts[1] || null, a1: parts[2] });
      });
      li.appendChild(a);
      ul.appendChild(li);
    });
    if (!(m.changes || []).length) ul.appendChild(el("li", "", t("nothing")));
    $("undo").hidden = !m.undo;
    $("delivery").hidden = false;
  }

  function send(o) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(o)); }

  function connect() {
    var info = (window.Asc.plugin && window.Asc.plugin.info) || {};
    var doc = info.documentId || info.documentTitle || "default";
    var url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + (typeof window.FORGE_BASE === "string" ? window.FORGE_BASE : "/forge") + "/livesheet/ws?doc=" + encodeURIComponent(doc) + "&title=" + encodeURIComponent(info.documentTitle || "");
    status(t("connecting"));
    var opened = false;
    ws = new WebSocket(url);
    ws.onopen = function () { opened = true; retry = 0; };
    ws.onmessage = function (e) {
      var m;
      try { m = JSON.parse(e.data); } catch (err) { return; }
      if (m.type === "ready") { status(t("connected", m.user)); setBusy(!!m.busy); }
      else if (m.type === "tool") onTool(m);
      else if (m.type === "busy") setBusy(true);
      else if (m.type === "reply") { botEl = null; }
      else if (m.type === "text") addText(m.text);
      else if (m.type === "done") { setBusy(false); botEl = null; stepsEl = null; showDelivery(m); }
      else if (m.type === "undone") {
        $("log").appendChild(el("div", m.ok ? "msg bot" : "msg err", m.ok ? t("undone") : t("undoFailed", m.error)));
        if (m.ok) $("delivery").hidden = true;
        scroll();
      } else if (m.type === "error") { $("log").appendChild(el("div", "msg err", m.message)); scroll(); }
    };
    ws.onclose = function () {
      ws = null;
      setBusy(false);
      // never opened: most likely no Nextcloud session (401); retry slowly either way
      status(opened ? t("offline") : t("refused"));
      setTimeout(connect, Math.min(30000, 2000 * Math.pow(2, retry++)));
    };
  }

  function ask() {
    var text = $("input").value.trim();
    if (!text || !ws) return;
    $("log").appendChild(el("div", "msg user", text));
    $("input").value = "";
    $("delivery").hidden = true;
    stepsEl = null;
    botEl = null;
    setBusy(true);
    send({ type: "ask", text: text });
    scroll();
  }

  window.Asc.plugin.init = function () {
    var l = String((window.Asc.plugin.info && window.Asc.plugin.info.lang) || "en").slice(0, 2).toLowerCase();
    lang = I18N[l] ? l : "en";
    document.documentElement.lang = lang;
    document.documentElement.dir = lang === "fa" || lang === "ar" ? "rtl" : "ltr";
    var nodes = document.querySelectorAll("[data-t]");
    for (var i = 0; i < nodes.length; i++) nodes[i].textContent = t(nodes[i].getAttribute("data-t"));
    $("input").placeholder = t("placeholder");
    $("send").addEventListener("click", ask);
    $("input").addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } });
    $("stop").addEventListener("click", function () { send({ type: "stop" }); });
    $("undo").addEventListener("click", async function () { await clearHighlights(); send({ type: "undo" }); });
    $("dismiss").addEventListener("click", async function () { await clearHighlights(); $("delivery").hidden = true; });
    connect();
  };

  window.Asc.plugin.button = function () {
    this.executeCommand("close", "");
  };
})(window);
