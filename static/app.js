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
  const fmtTimer = (sec) => {
    const s = Math.max(0, Math.floor(sec));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    const pad = (x) => String(x).padStart(2, "0");
    return h > 0 ? h + ":" + pad(m) + ":" + pad(r) : pad(m) + ":" + pad(r);
  };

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
  async function api(path, body, method) {
    const headers = { "Content-Type": "application/json" };
    if (inTelegram) headers["X-Telegram-Init-Data"] = tg.initData;
    else { const d = devUser(); headers["X-Dev-User-Id"] = d.id; headers["X-Dev-User-Name"] = encodeURIComponent(d.name).length === d.name.length ? d.name : "Guest"; }
    const m = method || (body === undefined ? "GET" : "POST");
    const res = await fetch(path, { method: m, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    let data = {}; try { data = await res.json(); } catch (e) {}
    if (!res.ok) { const err = new Error(data.detail || "Ошибка сервера (" + res.status + ")"); err.status = res.status; throw err; }
    return data;
  }

  // ---------- состояние
  let S = null;
  let upgrades = [];
  let pending = 0;
  let inflight = 0;
  let liveBalance = 0, liveEnergy = 0, liveBoostRem = 0, lastTick = performance.now();
  let config = { bot_username: "", skins: [], stars_shop: [] };

  function activeBoostMult() {
    return (S && S.boost_mult > 1 && liveBoostRem > 0) ? S.boost_mult : 1;
  }

  function applyState(st) {
    if (!st || !st.player) return;
    const prevLevel = S ? S.level : null;
    S = st.player; upgrades = st.upgrades || upgrades;
    liveBoostRem = Number(S.boost_remaining || 0);
    const local = pending + inflight;
    liveBalance = S.balance + Math.floor(local * S.tap_power * S.mult * activeBoostMult());
    liveEnergy = Math.max(0, S.energy - local * S.tap_power);
    const evolved = (S.evolved || []).filter((s) => s.min_level >= 5);
    render();
    if (evolved.length) evolveUp(evolved[evolved.length - 1]);
    else if (prevLevel && S.level > prevLevel) levelUp();
  }

  function render() {
    if (!S) return;
    const bMult = activeBoostMult();
    $("me-name").textContent = S.name;
    $("avatar").textContent = (S.name || "?").trim().charAt(0).toUpperCase() || "🪳";
    $("me-level").textContent = "Ур. " + S.level + " · " + S.level_name;
    $("s-tap").textContent = "+" + Math.max(1, Math.floor(S.tap_power * S.mult * bMult));
    $("s-hour").textContent = short(S.passive_per_hour);
    $("s-mult").textContent = bMult > 1 ? "x" + (Math.round(S.mult * bMult * 10) / 10) + " 🔥" : "x" + S.mult;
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
    const hasBoost = S.boost_mult > 1 && liveBoostRem > 0;
    $("boost-pill").classList.toggle("hidden", !hasBoost);
    if (hasBoost) {
      $("boost-mult-txt").textContent = "x" + S.boost_mult;
      $("boost-timer").textContent = fmtTimer(liveBoostRem);
    }
  }

  function tick() {
    const t = performance.now(); const dt = (t - lastTick) / 1000; lastTick = t;
    if (S) {
      liveEnergy = Math.min(S.max_energy, liveEnergy + S.regen * dt);
      liveBalance += (S.passive_per_hour / 3600) * dt;
      if (liveBoostRem > 0) {
        liveBoostRem = Math.max(0, liveBoostRem - dt);
        if (liveBoostRem === 0) render();
      }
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
    const gain = Math.floor(S.tap_power * S.mult * activeBoostMult()) || 1;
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
    if (page === "shop") loadShop();
    if (page === "tasks") loadTasks();
    if (page === "collection") loadSkins();
    if (page === "top") loadTop();
    if (page === "friends") loadFriends();
    if (page === "admin") loadAdmin();
    if (tg && tg.BackButton) { page === "tap" ? tg.BackButton.hide() : tg.BackButton.show(); }
  }
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => go(b.dataset.go)));
  $("admin-btn").addEventListener("click", () => go("admin"));
  $("shop-btn").addEventListener("click", () => go("shop"));
  $("open-shop-btn").addEventListener("click", () => go("shop"));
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

  // ---------- магазин Telegram Stars
  async function loadShop() {
    try {
      const items = (config.stars_shop && config.stars_shop.length) ? config.stars_shop : (await api("/api/stars/shop")).items;
      $("stars-shop").innerHTML = items.map((it) =>
        '<div class="item shop-card"><div class="ico">' + it.emoji + '</div><div class="body"><div class="title">' + esc(it.title) +
        '</div><div class="sub">' + esc(it.desc) + '</div></div>' +
        '<button class="btn gold" data-star-buy="' + esc(it.id) + '">⭐ ' + it.stars + '</button></div>'
      ).join("");
      $("stars-shop").querySelectorAll("[data-star-buy]").forEach((b) => b.addEventListener("click", async () => {
        b.disabled = true;
        try {
          const res = await api("/api/stars/invoice", { item_id: b.dataset.starBuy });
          if (tg && tg.openInvoice) {
            tg.openInvoice(res.invoice_url, async (status) => {
              b.disabled = false;
              if (status === "paid") {
                haptic("ok");
                toast("⭐ Оплата прошла! Начисляем награду...");
                setTimeout(async () => {
                  try { applyState(await api("/api/state")); } catch (e) {}
                }, 1200);
              } else if (status === "failed") {
                haptic("error"); toast("Оплата не прошла", true);
              }
            });
          } else {
            window.open(res.invoice_url, "_blank");
            b.disabled = false;
          }
        } catch (e) {
          haptic("error"); toast(e.message, true); b.disabled = false;
        }
      }));
    } catch (e) { toast(e.message, true); }
  }

  // ---------- задания
  function openLink(url) {
    if (tg && tg.openTelegramLink && url.startsWith("https://t.me/")) tg.openTelegramLink(url);
    else if (tg && tg.openLink) tg.openLink(url);
    else window.open(url, "_blank");
  }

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

      const sp = d.sponsor_tasks || [];
      $("sponsor-tasks").innerHTML = sp.map((t) => {
        const btn = t.claimed
          ? '<span class="badge">✔ Готово</span>'
          : '<button class="btn" data-sp-id="' + t.id + '" data-sp-url="' + esc(t.url) + '" data-sp-sub="' + (t.require_sub ? "1" : "0") + '">Перейти</button>';
        return '<div class="item sponsor-item"><div class="ico">📢</div><div class="body"><div class="title">' + esc(t.title) +
          '<span class="sponsor-tag">Партнёр</span></div><div class="sub">+' + fmt(t.reward) + " TARA" +
          (t.require_sub ? " · проверка подписки" : "") + "</div></div>" + btn + "</div>";
      }).join("");
      $("sponsor-tasks").querySelectorAll("[data-sp-id]").forEach((b) => b.addEventListener("click", async () => {
        if (!b.dataset.opened) {
          b.dataset.opened = "1";
          openLink(b.dataset.spUrl);
          b.textContent = b.dataset.spSub === "1" ? "Проверить" : "Забрать";
          return;
        }
        b.disabled = true;
        const st = await action(() => api("/api/sponsor_tasks/claim", { task_id: Number(b.dataset.spId) }), (r) => "🎉 +" + fmt(r.reward) + " TARA");
        if (st) loadTasks(); else b.disabled = false;
      }));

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
          openLink(b.dataset.link);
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
      const names = {
        players: "Игроков", active_24h: "Активных 24ч", new_24h: "Новых 24ч",
        total_taps: "Всего тапов", total_earned: "Всего TARA", total_balance: "TARA на балансах",
        referrals: "Рефералов", skins_unlocked: "Эволюций",
        stars_earned: "⭐ Звёзд", star_purchases: "Покупок ⭐", sponsor_tasks: "Рекл. заданий",
      };
      $("admin-stats").innerHTML = Object.keys(s).map((k) => '<div class="stat"><small>' + (names[k] || k) + "</small><b>" + short(s[k]) + "</b></div>").join("");
    } catch (e) { toast(e.message, true); }
    loadSponsorAdmin();
    loadPlayers();
  }
  async function loadSponsorAdmin() {
    try {
      const d = await api("/api/admin/sponsor_tasks");
      $("adm-sponsor-list").innerHTML = (d.tasks || []).map((t) =>
        '<div class="item"><div class="body"><div class="title">' + esc(t.title) +
        (t.active ? "" : ' <span class="badge">выкл</span>') +
        '</div><div class="sub">+' + short(t.reward) + " TARA · вып. " + t.claims +
        (t.require_sub ? " · " + esc(t.channel_username || "") : "") +
        '</div></div><div class="adm-sp-actions">' +
        '<button class="btn ghost sm" data-sp-toggle="' + t.id + '">' + (t.active ? "⏸" : "▶") + "</button>" +
        '<button class="btn danger sm" data-sp-del="' + t.id + '">🗑</button></div></div>'
      ).join("") || '<p class="muted center" style="font-size:13px">Рекламных заданий пока нет</p>';
      $("adm-sponsor-list").querySelectorAll("[data-sp-toggle]").forEach((b) => b.addEventListener("click", async () => {
        try { await api("/api/admin/sponsor_tasks/" + b.dataset.spToggle + "/toggle", {}); toast("✅ Статус обновлён"); loadSponsorAdmin(); }
        catch (e) { toast(e.message, true); }
      }));
      $("adm-sponsor-list").querySelectorAll("[data-sp-del]").forEach((b) => b.addEventListener("click", async () => {
        try { await api("/api/admin/sponsor_tasks/" + b.dataset.spDel, undefined, "DELETE"); toast("🗑 Удалено"); loadSponsorAdmin(); }
        catch (e) { toast(e.message, true); }
      }));
    } catch (e) { toast(e.message, true); }
  }
  $("adm-sp-add").addEventListener("click", async () => {
    try {
      await api("/api/admin/sponsor_tasks", {
        title: $("adm-sp-title").value.trim(),
        reward: Number($("adm-sp-reward").value) || 0,
        url: $("adm-sp-url").value.trim(),
        channel_username: $("adm-sp-channel").value.trim() || null,
        require_sub: $("adm-sp-sub").checked,
      });
      $("adm-sp-title").value = ""; $("adm-sp-reward").value = ""; $("adm-sp-url").value = ""; $("adm-sp-channel").value = ""; $("adm-sp-sub").checked = false;
      toast("📢 Задание добавлено!"); haptic("ok"); loadSponsorAdmin();
    } catch (e) { haptic("error"); toast(e.message, true); }
  });
  // ---------- админ: все игроки
  const ADM_PAGE = 100;
  let admSort = "newest";
  let admLoaded = [];
  let admHasMore = false;
  const MONTHS_RU = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
  function fmtWhen(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000), n = new Date();
    const pad = (x) => String(x).padStart(2, "0");
    const hm = pad(d.getHours()) + ":" + pad(d.getMinutes());
    const sameDay = d.toDateString() === n.toDateString();
    const yest = new Date(n.getTime() - 86400000).toDateString() === d.toDateString();
    if (sameDay) return "сегодня " + hm;
    if (yest) return "вчера " + hm;
    return d.getDate() + " " + MONTHS_RU[d.getMonth()] + (d.getFullYear() !== n.getFullYear() ? " " + d.getFullYear() : "") + ", " + hm;
  }
  function ago(ts) {
    if (!ts) return "—";
    const sec = Math.max(0, Date.now() / 1000 - ts);
    if (sec < 300) return "🟢 сейчас";
    if (sec < 3600) return Math.floor(sec / 60) + " мин назад";
    if (sec < 86400) return Math.floor(sec / 3600) + " ч назад";
    return fmtWhen(ts);
  }
  function playerRow(p, i) {
    const uname = (p.username || "").replace(/^@/, "");
    const userHtml = uname
      ? '<a class="adm-username" href="https://t.me/' + encodeURIComponent(uname) + '" target="_blank" rel="noopener" data-tg-user="' + esc(uname) + '">@' + esc(uname) + "</a>"
      : '<span class="adm-nouser">без @username</span>';
    return '<div class="item adm-player" data-pick="' + p.id + '"><div class="adm-num">' + (i + 1) + '</div><div class="body">' +
      '<div class="title adm-user-line">' + userHtml + ' <span class="adm-name">' + esc(p.first_name || p.name || "Игрок") + "</span></div>" +
      '<div class="sub">ID: ' + p.id + " · Ур. " + p.level + " · тапов " + short(p.taps) + (p.referrals ? " · 👥 " + p.referrals : "") + "</div>" +
      '<div class="sub">📅 Зашёл: ' + esc(fmtWhen(p.created_at)) + " · ⏱ " + esc(ago(p.last_seen)) + "</div>" +
      '</div><div class="score">🪙 ' + short(p.balance) + "</div></div>";
  }
  function renderPlayers() {
    $("adm-players").innerHTML = admLoaded.map(playerRow).join("") || '<p class="muted center">Никого не найдено</p>';
    $("adm-players").querySelectorAll("[data-pick]").forEach((el) => el.addEventListener("click", (e) => {
      const link = e.target.closest("[data-tg-user]");
      if (link) {
        e.preventDefault(); e.stopPropagation();
        const url = "https://t.me/" + link.dataset.tgUser;
        if (tg && tg.openTelegramLink && inTelegram) tg.openTelegramLink(url); else window.open(url, "_blank", "noopener");
        return;
      }
      $("adm-id").value = el.dataset.pick; haptic("light"); toast("🎯 Выбран игрок " + el.dataset.pick);
      const card = $("adm-id").closest(".card"); if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    }));
    $("adm-more").classList.toggle("hidden", !admHasMore);
  }
  async function loadPlayers(append) {
    const offset = append ? admLoaded.length : 0;
    try {
      const d = await api("/api/admin/players?sort=" + admSort + "&limit=" + ADM_PAGE + "&offset=" + offset + "&q=" + encodeURIComponent($("adm-q").value.trim()));
      const list = d.players || [];
      admLoaded = append ? admLoaded.concat(list) : list;
      admHasMore = !!d.has_more;
      const q = $("adm-q").value.trim();
      const totalAll = d.total_players ?? d.total;
      $("adm-players-title").textContent = "👥 Все игроки (" + fmt(totalAll) + ")";
      const withU = d.with_username;
      $("adm-players-meta").textContent = (q ? "Найдено: " + fmt(d.total) + " · " : "") + "Показано: " + fmt(admLoaded.length) + " из " + fmt(d.total) +
        (withU != null ? " · с @username: " + fmt(withU) : "");
      renderPlayers();
      if (admHasMore) $("adm-more").textContent = "Показать ещё (" + fmt(d.total - admLoaded.length) + ")";
    } catch (e) { toast(e.message, true); }
  }
  document.querySelectorAll("#adm-sort .sort-pill").forEach((b) => b.addEventListener("click", () => {
    admSort = b.dataset.sort;
    document.querySelectorAll("#adm-sort .sort-pill").forEach((x) => x.classList.toggle("active", x === b));
    haptic("light"); loadPlayers(false);
  }));
  $("adm-more").addEventListener("click", () => loadPlayers(true));
  $("adm-copy-users").addEventListener("click", async () => {
    const names = admLoaded.filter((p) => p.username).map((p) => "@" + String(p.username).replace(/^@/, ""));
    if (!names.length) { toast("Среди загруженных нет @username", true); return; }
    const text = names.join("\n");
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch (e) {
      try {
        const ta = document.createElement("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
        document.body.appendChild(ta); ta.select(); ok = document.execCommand("copy"); ta.remove();
      } catch (e2) { ok = false; }
    }
    if (ok) { toast("📋 Скопировано @юзернеймов: " + names.length); haptic("ok"); } else toast("Не удалось скопировать", true);
  });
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
  function modal(html) {
    $("modal-box").innerHTML = html;
    $("modal").classList.remove("hidden");
    $("modal-box").querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => $("modal").classList.add("hidden")));
  }
  $("modal").addEventListener("click", (e) => { if (e.target.id === "modal") $("modal").classList.add("hidden"); });
  function evolveUp(s) {
    haptic("ok");
    modal('<div class="evo-pop"><div class="evo-badge">🧬 ЭВОЛЮЦИЯ!</div><img class="evo-img" src="' + s.image + '" alt=""/><div class="big">' + esc(s.name) +
      '</div><div class="rar r-' + s.rarity + '">' + s.rarity + ' · множитель x' + s.mult + '</div><p class="muted">' + esc(s.desc) +
      '</p><button class="btn" data-close>Круто!</button></div>');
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
