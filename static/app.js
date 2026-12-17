/* TaraCoin — клиент Telegram Mini App */
(() => {
  "use strict";
  window.__TC_LOADED = true;
  const tg = window.Telegram && window.Telegram.WebApp;
  const inTelegram = !!(tg && tg.initData);
  const $ = (id) => document.getElementById(id);
  const fmt = (n) => Math.floor(n).toLocaleString("ru-RU");
  const short = (n) => n >= 1e9 ? (n / 1e9).toFixed(1) + "B" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e4 ? (n / 1e3).toFixed(1) + "K" : fmt(n);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // ---------- Telegram
  if (tg) {
    try {
      tg.ready(); tg.expand();
      tg.setHeaderColor && tg.setHeaderColor("#050805");
      tg.setBackgroundColor && tg.setBackgroundColor("#050805");
      tg.disableVerticalSwipes && tg.disableVerticalSwipes();
    } catch (e) {}
  }
  const haptic = (type) => {
    try {
      const h = tg && tg.HapticFeedback; if (!h) return;
      if (type === "ok" || type === "error" || type === "warning") h.notificationOccurred(type === "ok" ? "success" : type);
      else h.impactOccurred(type || "light");
    } catch (e) {}
  };

  // ---------- браузерный режим (вне Telegram)
  function devUser() {
    let id = localStorage.getItem("tc_dev_id");
    if (!id) { id = String(100000 + Math.floor(Math.random() * 899999999)); localStorage.setItem("tc_dev_id", id); }
    return { id, name: localStorage.getItem("tc_dev_name") || "Гость " + id.slice(-4) };
  }

  // ---------- API
  async function api(path, body) {
    const headers = { "Content-Type": "application/json" };
    if (inTelegram) headers["X-Telegram-Init-Data"] = tg.initData;
    else { const d = devUser(); headers["X-Dev-User-Id"] = d.id; headers["X-Dev-User-Name"] = encodeURIComponent(d.name).length === d.name.length ? d.name : "Guest"; }
    const res = await fetch(path, { method: body === undefined ? "GET" : "POST", headers, body: body === undefined ? undefined : JSON.stringify(body) });
    let data = {}; try { data = await res.json(); } catch (e) {}
    if (!res.ok) { const err = new Error(data.detail || "Ошибка сервера (" + res.status + ")"); err.status = res.status; throw err; }
    return data;
  }

  // ---------- состояние
  let S = null;            // авторитетное состояние с сервера (player)
  let upgrades = [];
  let pending = 0;         // тапы, ещё не отправленные
  let inflight = 0;        // тапы в полёте
  let liveBalance = 0, liveEnergy = 0, lastTick = performance.now();
  let config = { bot_username: "", skins: [] };

  function applyState(st) {
    if (!st || !st.player) return;
    const prevLevel = S ? S.level : null;
    S = st.player; upgrades = st.upgrades || upgrades;
    // поверх серверного состояния накладываем ещё не подтверждённые тапы
    const local = pending + inflight;
    liveBalance = S.balance + Math.floor(local * S.tap_power * S.mult);
    liveEnergy = Math.max(0, S.energy - local * S.tap_power);
    const evolved = (S.evolved || []).filter((s) => s.min_level >= 5);
    render();
    if (evolved.length) evolveUp(evolved[evolved.length - 1]);
    else if (prevLevel && S.level > prevLevel) levelUp();
  }

  function render() {
    if (!S) return;
    $("me-name").textContent = S.name;
    $("avatar").textContent = (S.name || "?").trim().charAt(0).toUpperCase() || "🪳";
    $("me-level").textContent = "Ур. " + S.level + " · " + S.level_name;
    $("s-tap").textContent = "+" + S.earn_per_tap;
    $("s-hour").textContent = short(S.passive_per_hour);
    $("s-mult").textContent = "x" + S.mult;
    $("lvl-name").textContent = "Ур. " + S.level + " " + S.level_name;
    $("lvl-next").textContent = S.next_level_at ? short(S.total_earned) + " / " + short(S.next_level_at) : "MAX";
    $("lvl-fill").style.width = Math.min(100, S.level_progress * 100) + "%";
    $("regen-text").textContent = "+" + S.regen + "/сек";
    if ($("roach").getAttribute("src") !== S.skin_image) $("roach").src = S.skin_image;
    $("roach-zone").classList.toggle("stage-mythic", /lvl(45|50)/.test(S.skin_image || ""));
    $("evo-hint").textContent = S.next_stage_level ? "🧬 Следующая эволюция на ур. " + S.next_stage_level + " · x" + S.mult + " за тап" : "👑 Максимальная эволюция · x" + S.mult + " за тап";
    $("admin-btn").classList.toggle("hidden", !S.is_admin);
    $("daily-pill").classList.toggle("hidden", !S.daily_available);
    $("tasks-dot").classList.toggle("hidden", !S.daily_available);
    renderLive();
    if (current === "boost") renderUpgrades();
  }

  function renderLive() {
    if (!S) return;
    $("balance").textContent = fmt(liveBalance);
    $("boost-balance").textContent = fmt(liveBalance);
    $("energy-text").textContent = Math.floor(liveEnergy) + " / " + S.max_energy;
    $("energy-fill").style.width = Math.min(100, (liveEnergy / S.max_energy) * 100) + "%";
    $("roach-zone").classList.toggle("empty", liveEnergy < S.tap_power);
  }

  // клиентская регенерация энергии и пассивный доход
  function tick() {
    const t = performance.now(); const dt = (t - lastTick) / 1000; lastTick = t;
    if (S) {
      liveEnergy = Math.min(S.max_energy, liveEnergy + S.regen * dt);
      liveBalance += (S.passive_per_hour / 3600) * dt;
      renderLive();
    }
    requestAnimationFrame(tick);
  }

  // ---------- тапы
  const zone = $("roach-zone");
  function doTap(x, y) {
    if (!S) return;
    if (liveEnergy < S.tap_power) {
      haptic("error"); zone.classList.remove("shake"); void zone.offsetWidth; zone.classList.add("shake");
      toast("⚡ Энергия закончилась — подожди немного", true); return;
    }
    pending++;
    liveEnergy -= S.tap_power;
    const gain = Math.floor(S.tap_power * S.mult) || 1;
    liveBalance += gain;
    haptic("light");
    const pop = document.createElement("div");
    pop.className = "pop"; pop.textContent = "+" + gain;
    pop.style.left = x + "px"; pop.style.top = y + "px";
    zone.appendChild(pop); setTimeout(() => pop.remove(), 900);
    zone.classList.add("pressed"); setTimeout(() => zone.classList.remove("pressed"), 80);
    renderLive();
    if (pending >= 40) flush();
  }
  zone.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const r = zone.getBoundingClientRect();
    doTap(e.clientX - r.left, e.clientY - r.top);
  });
  zone.addEventListener("contextmenu", (e) => e.preventDefault());

  let flushing = false;
  async function flush() {
    if (flushing || pending === 0) return;
    flushing = true; inflight = pending; pending = 0;
    try {
      const st = await api("/api/tap", { count: inflight });
      inflight = 0; applyState(st);
    } catch (e) {
      pending += inflight; inflight = 0;
      if (e.status === 401) fatal(e.message);
    } finally { flushing = false; }
  }
  setInterval(flush, 1000);
  document.addEventListener("visibilitychange", () => { if (document.hidden) flush(); });
  window.addEventListener("pagehide", flush);

  // ---------- навигация
  let current = "tap";
  function go(page) {
    if (page !== "tap") flush();
    current = page;
    document.querySelectorAll(".page").forEach((p) => p.classList.toggle("active", p.dataset.page === page));
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.go === page));
    $("pages").scrollTop = 0;
    haptic("soft");
    if (page === "boost") renderUpgrades();
    if (page === "tasks") loadTasks();
    if (page === "collection") loadSkins();
    if (page === "top") loadTop();
    if (page === "friends") loadFriends();
    if (page === "admin") loadAdmin();
    if (tg && tg.BackButton) { page === "tap" ? tg.BackButton.hide() : tg.BackButton.show(); }
  }
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => go(b.dataset.go)));
  $("admin-btn").addEventListener("click", () => go("admin"));
  $("daily-pill").addEventListener("click", () => go("tasks"));
  if (tg && tg.BackButton) tg.BackButton.onClick(() => go("tap"));

  async function action(fn, okMsg) {
    try { await flush(); const st = await fn(); applyState(st); haptic("ok"); if (okMsg) toast(typeof okMsg === "function" ? okMsg(st) : okMsg); return st; }
    catch (e) { haptic("error"); toast(e.message, true); return null; }
  }

  // ---------- улучшения
  function renderUpgrades() {
    $("upgrades").innerHTML = upgrades.map((u) => {
      const maxed = u.cost === null; const can = !maxed && liveBalance >= u.cost;
      return '<div class="item"><div class="ico">' + u.emoji + '</div><div class="body"><div class="title">' + esc(u.name) +
        ' <span class="badge">ур. ' + u.level + "/" + u.max + '</span></div><div class="sub">' + esc(u.desc) + "</div></div>" +
        '<button class="btn gold" data-up="' + u.key + '"' + (can ? "" : " disabled") + ">" + (maxed ? "MAX" : "🪙 " + short(u.cost)) + "</button></div>";
    }).join("");
    $("upgrades").querySelectorAll("[data-up]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true;
      await action(() => api("/api/upgrade", { key: b.dataset.up }), "✅ Улучшение куплено!");
      renderUpgrades();
    }));
  }

  // ---------- задания
  async function loadTasks() {
    try {
      const d = await api("/api/tasks");
      const daily = d.daily;
      $("daily-sub").textContent = daily.available ? "День " + daily.next_day + ": +" + fmt(daily.reward) + " TARA" : "Серия: " + daily.streak + " дн. Возвращайся завтра!";
      $("daily-btn").disabled = !daily.available;
      $("days").innerHTML = daily.rewards.map((r, i) => {
        const day = i + 1; const done = daily.available ? day < daily.next_day : day <= daily.streak;
        const next = daily.available && day === Math.min(daily.next_day, 7);
        return '<div class="day' + (done ? " done" : "") + (next ? " next" : "") + '">День ' + day + "<b>" + short(r) + "</b></div>";
      }).join("");
      $("tasks").innerHTML = d.tasks.map((t) => {
        const pct = Math.min(100, (t.progress / t.goal) * 100);
        const btn = t.claimed ? '<span class="badge">✔ Готово</span>'
          : t.type === "link" ? '<button class="btn" data-link="' + esc(t.url) + '" data-task="' + t.id + '">Перейти</button>'
          : '<button class="btn" data-task="' + t.id + '"' + (t.claimable ? "" : " disabled") + ">Забрать</button>";
        return '<div class="item"><div class="ico">' + t.icon + '</div><div class="body"><div class="title">' + esc(t.title) +
          '</div><div class="sub">+' + fmt(t.reward) + " TARA · " + short(t.progress) + " / " + short(t.goal) + '</div><div class="prog"><i style="width:' + pct + '%"></i></div></div>' + btn + "</div>";
      }).join("");
      $("tasks").querySelectorAll("[data-task]").forEach((b) => b.addEventListener("click", async () => {
        if (b.dataset.link && !b.dataset.opened) {
          b.dataset.opened = "1";
          if (tg && tg.openTelegramLink && b.dataset.link.startsWith("https://t.me/")) tg.openTelegramLink(b.dataset.link); else window.open(b.dataset.link, "_blank");
          b.textContent = "Забрать"; return;
        }
        b.disabled = true;
        await action(() => api("/api/tasks/claim", { task_id: b.dataset.task }), (st) => "🎉 +" + fmt(st.reward) + " TARA");
        loadTasks();
      }));
    } catch (e) { toast(e.message, true); }
  }
  $("daily-btn").addEventListener("click", async () => {
    $("daily-btn").disabled = true;
    const st = await action(() => api("/api/daily/claim", {}));
    if (st) modal('<div style="font-size:54px">🎁</div><b>Ежедневный бонус</b><div class="big">+' + fmt(st.reward) + ' TARA</div><p class="muted">Серия: ' + st.player.daily_streak + ' дн.</p><button class="btn" data-close>Круто!</button>');
    loadTasks();
  });

  // ---------- коллекция
  async function loadSkins() {
    try {
      const d = await api("/api/skins");
      $("skins").innerHTML = d.skins.map((s) => {
        let btn;
        if (s.active) btn = '<button class="btn ghost" disabled>✔ Выбран</button>';
        else if (s.owned) btn = '<button class="btn" data-equip="' + s.id + '">Выбрать</button>';
        else btn = '<button class="btn gold" disabled>🔒 Ур. ' + s.min_level + "</button>";
        return '<div class="skin' + (s.owned ? "" : " locked") + (s.active ? " active" : "") + (s.current_stage ? " current" : "") + '">' +
          '<div class="lvl-tag">Ур. ' + s.min_level + "</div>" + (s.owned ? "" : '<div class="lock">🔒</div>') +
          '<img src="' + s.image + '" alt="" loading="lazy"/><div class="name">' + esc(s.name) + '</div><div class="rar r-' + s.rarity + '">' + s.rarity + " · x" + s.mult + "</div>" + btn + "</div>";
      }).join("");
      $("skins").querySelectorAll("[data-equip]").forEach((b) => b.addEventListener("click", async () => {
        await action(() => api("/api/skins/equip", { skin_id: b.dataset.equip }), "🪳 Облик выбран!"); loadSkins();
      }));
    } catch (e) { toast(e.message, true); }
  }

  // ---------- топ
  async function loadTop() {
    try {
      const d = await api("/api/leaderboard");
      $("me-rank").innerHTML = "<div><div class=\"muted\">Твоё место</div><b style=\"font-size:22px\">#" + d.me.rank + '</b> <span class="muted">из ' + d.players + '</span></div><div class="score">🪙 ' + short(d.me.total_earned) + "</div>";
      $("leaders").innerHTML = d.top.map((p) => '<div class="item' + (p.id === d.me.id ? " me" : "") + '"><div class="rank r' + p.rank + '">' + (p.rank <= 3 ? ["🥇", "🥈", "🥉"][p.rank - 1] : p.rank) +
        '</div><img class="lb-ava" src="' + p.skin_image + '" alt=""/><div class="body"><div class="title">' + esc(p.name) + '</div><div class="sub">Уровень ' + p.level + '</div></div><div class="score">' + short(p.total_earned) + "</div></div>").join("") || '<p class="muted center">Пока пусто</p>';
    } catch (e) { toast(e.message, true); }
  }

  // ---------- друзья
  let refLink = "";
  async function loadFriends() {
    try {
      const d = await api("/api/referrals");
      refLink = d.link;
      $("ref-link").textContent = d.link || "Укажи BOT_USERNAME на сервере";
      $("ref-bonus").textContent = fmt(d.bonus_inviter); $("ref-bonus-friend").textContent = fmt(d.bonus_friend);
      $("ref-count").textContent = d.count;
      $("friends").innerHTML = d.friends.map((f) => '<div class="item"><div class="ico">🪳</div><div class="body"><div class="title">' + esc(f.name) + '</div></div><div class="score">' + short(f.total_earned) + "</div></div>").join("") ||
        '<p class="muted center">Пока никого. Отправь ссылку друзьям!</p>';
    } catch (e) { toast(e.message, true); }
  }
  $("share-btn").addEventListener("click", () => {
    if (!refLink) return;
    const text = "🪳 Залетай в TaraCoin — тапай таракана, зарабатывай TARA и прокачай его до 50 уровня! Бонус на старте 🎁";
    const url = "https://t.me/share/url?url=" + encodeURIComponent(refLink) + "&text=" + encodeURIComponent(text);
    if (tg && tg.openTelegramLink && inTelegram) tg.openTelegramLink(url); else window.open(url, "_blank");
  });
  $("copy-btn").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(refLink); toast("📋 Ссылка скопирована"); haptic("ok"); }
    catch (e) { toast("Не удалось скопировать", true); }
  });

  // ---------- админка
  const admTarget = () => $("adm-id").value.trim();
  function admShow(r, msg) {
    $("adm-result").innerHTML = msg + "<br/>" + esc(r.name) + (r.username ? " (@" + esc(r.username) + ")" : "") + " · ID " + r.id +
      " · Ур. " + r.level + " · 🪙 " + fmt(r.balance) + " · ⚡ " + Math.floor(r.energy) + "/" + r.max_energy;
  }
  async function loadAdmin() {
    if (S) $("adm-me").textContent = "Твой ID: " + S.id + (S.username ? " · @" + S.username : "");
    try {
      const s = await api("/api/admin/stats");
      const names = { players: "Игроков", active_24h: "Активных 24ч", new_24h: "Новых 24ч", total_taps: "Всего тапов", total_earned: "Всего TARA", total_balance: "TARA на балансах", referrals: "Рефералов", skins_unlocked: "Эволюций" };
      $("admin-stats").innerHTML = Object.keys(s).map((k) => '<div class="stat"><small>' + (names[k] || k) + "</small><b>" + short(s[k]) + "</b></div>").join("");
    } catch (e) { toast(e.message, true); }
    loadPlayers();
  }
  async function loadPlayers() {
    try {
      const d = await api("/api/admin/players?limit=50&q=" + encodeURIComponent($("adm-q").value.trim()));
      $("adm-players").innerHTML = d.players.map((p) => '<div class="item" data-pick="' + p.id + '"><div class="body"><div class="title">' + esc(p.name) +
        (p.username ? ' <span class="muted">@' + esc(p.username) + "</span>" : "") + '</div><div class="sub">ID ' + p.id + " · Ур. " + p.level + " · тапов " + short(p.taps) +
        '</div></div><div class="score">' + short(p.balance) + "</div></div>").join("") || '<p class="muted center">Никого не найдено</p>';
      $("adm-players").querySelectorAll("[data-pick]").forEach((el) => el.addEventListener("click", () => { $("adm-id").value = el.dataset.pick; haptic("light"); toast("🎯 Выбран игрок " + el.dataset.pick); }));
    } catch (e) { toast(e.message, true); }
  }
  async function admCall(path, body, msg) {
    if (!body.player) { toast("Укажи ID или @username игрока", true); return; }
    try { const r = await api(path, body); admShow(r, msg); toast(msg); haptic("ok"); loadPlayers(); if (S && r.id === S.id) api("/api/state").then(applyState).catch(() => {}); }
    catch (e) { haptic("error"); toast(e.message, true); }
  }
  $("adm-self").addEventListener("click", () => { if (S) $("adm-id").value = String(S.id); });
  $("adm-grant").addEventListener("click", () => admCall("/api/admin/grant", { player: admTarget(), amount: Number($("adm-amount").value) || 0 }, "✅ TARA начислены"));
  $("adm-refill").addEventListener("click", () => admCall("/api/admin/refill", { player: admTarget() }, "⚡ Энергия восстановлена"));
  $("adm-setlevel").addEventListener("click", () => admCall("/api/admin/set_level", { player: admTarget(), level: Number($("adm-level").value) || 1 }, "🏅 Уровень установлен"));
  $("adm-search").addEventListener("click", loadPlayers);
  $("adm-q").addEventListener("keydown", (e) => { if (e.key === "Enter") loadPlayers(); });

  // ---------- UI helpers
  let toastTimer;
  function toast(msg, err) {
    const t = $("toast"); t.textContent = msg; t.classList.toggle("err", !!err); t.classList.add("show");
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
  }
  function modal(html, cls) {
    $("modal-box").className = "modal-box" + (cls ? " " + cls : "");
    $("modal-box").innerHTML = html; $("modal").classList.remove("hidden");
    $("modal-box").querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => $("modal").classList.add("hidden")));
  }
  $("modal").addEventListener("click", (e) => { if (e.target.id === "modal") $("modal").classList.add("hidden"); });
  function evolveUp(s) {
    haptic("ok");
    const z = $("roach-zone"); z.classList.remove("evolve"); void z.offsetWidth; z.classList.add("evolve");
    modal('<img src="' + s.image + '" alt=""/><b>🧬 ЭВОЛЮЦИЯ! Ур. ' + s.min_level + '</b><div class="big">' + esc(s.name) + '</div><p class="muted">' + esc(s.desc) +
      '<br/>Доход за тап теперь <b class="gold">x' + s.mult + '</b></p><button class="btn gold" data-close>Круто!</button>', "evo");
  }
  function levelUp() {
    haptic("ok");
    modal('<div style="font-size:54px">🏅</div><b>Новый уровень!</b><div class="big">Ур. ' + S.level + '</div><p class="muted">Теперь ты — ' + esc(S.level_name) + '</p><button class="btn" data-close>Вперёд!</button>');
  }
  function fatal(msg) {
    $("splash").classList.remove("hidden");
    $("splash-msg").innerHTML = "⚠️ " + esc(msg) + (inTelegram ? "" : "<br/><br/>Открой игру через Telegram-бота.");
    document.querySelector(".loader").classList.add("hidden");
  }

  // ---------- старт
  async function boot() {
    try {
      const params = new URLSearchParams(location.search);
      const startParam = (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || params.get("startapp") || null;
      const [cfg, st] = await Promise.all([api("/api/config"), api("/api/init", { start_param: startParam, ref: params.get("ref") })]);
      config = cfg;
      applyState(st);
      $("splash").classList.add("hidden"); $("app").classList.remove("hidden");
      if (!inTelegram) toast("🌐 Браузерный режим (вне Telegram)");
      if (st.is_new && st.referred_by) modal('<div style="font-size:54px">🎉</div><b>Тебя пригласил друг!</b><div class="big">+' + fmt(st.player.balance) + ' TARA</div><button class="btn" data-close>Начать</button>');
      else if (st.offline_earned > 0) modal('<div style="font-size:54px">🤖</div><b>Пока тебя не было</b><div class="big">+' + fmt(st.offline_earned) + ' TARA</div><p class="muted">Авто-тапер работал за тебя</p><button class="btn" data-close>Забрать</button>');
      requestAnimationFrame(tick);
      setInterval(() => { if (pending === 0 && !flushing && !document.hidden) api("/api/state").then(applyState).catch(() => {}); }, 30000);
    } catch (e) { fatal(e.message); }
  }
  boot();
})();
