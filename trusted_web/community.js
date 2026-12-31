/* ChatApp community programs: feedback, polls, weekly updates and badges. */
(() => {
  "use strict";

  const CA = window.ChatApp;
  if (!CA) return;
  const { $, api, esc, toast, fmtDate, state } = CA;
  const fail = (e) => toast((CA.friendly && CA.friendly(e)) || (e && e.message) || "Something went wrong", "error");

  const RARITY_LABELS = { common: "Common", rare: "Rare", epic: "Epic", legendary: "Legendary" };
  const STATUS_CLASS = {
    new: "accent", reviewing: "warn", planned: "accent",
    in_progress: "warn", shipped: "ok", declined: "danger",
  };

  let activeTab = "feedback";
  let tabSeq = 0;
  let adminSection = "badges";
  let adminData = null;

  function pixelBadge(badge, extra = "") {
    const rows = Array.isArray(badge.pixels) ? badge.pixels : [];
    const size = rows.length || 12;
    const cells = rows.flat().map((color) => (
      `<span class="pixel${color ? " on" : ""}"${color ? ` style="background:${esc(color)}"` : ""}></span>`
    )).join("");
    return `<div class="pixel-badge ${extra}" style="--badge-color:${esc(badge.color || "#00e0ff")}" title="${esc(badge.name || "Badge")}">
      <div class="pixel-grid" style="grid-template-columns:repeat(${size},1fr)">${cells}</div>
    </div>`;
  }

  function badgesHtml(badges) {
    if (!Array.isArray(badges) || !badges.length) return "";
    return `<div class="profile-badges">
      <div class="profile-badges-title">🏅 Badges</div>
      <div class="profile-badge-list">
        ${badges.map((badge) => `<div class="profile-badge rarity-${esc(badge.rarity || "common")}" title="${esc(badge.description || badge.name || "")}">
          ${pixelBadge(badge)}
          <span>${esc(badge.name || "Badge")}</span>
        </div>`).join("")}
      </div>
    </div>`;
  }

  function progressBar(value) {
    const pct = Math.max(0, Math.min(100, Math.round((Number(value) || 0) * 100)));
    return `<div class="badge-progress"><span style="width:${pct}%"></span></div>`;
  }

  function badgeCard(badge) {
    const earned = !!badge.earned;
    const kind = badge.kind || "manual";
    const threshold = Number(badge.threshold || 0);
    const progress = Number(badge.progress || 0);
    let hint = "";
    if (!earned && kind === "invite") {
      hint = `<div class="muted tiny">${threshold} accepted invite${threshold === 1 ? "" : "s"} needed</div>`;
    } else if (!earned && kind === "early_member") {
      hint = '<div class="muted tiny">Reserved for the first 50 members.</div>';
    } else if (earned && badge.source) {
      hint = `<div class="muted tiny">Earned via ${esc(badge.source.replace(/_/g, " "))}${badge.granted_at ? " · " + esc(fmtDate(badge.granted_at)) : ""}</div>`;
    }
    return `<div class="badge-card ${earned ? "earned" : "locked"} rarity-${esc(badge.rarity || "common")}">
      <div class="badge-card-art">${pixelBadge(badge)}</div>
      <div class="badge-card-main">
        <div class="badge-card-title">${esc(badge.name)} <span class="pill">${esc(RARITY_LABELS[badge.rarity] || badge.rarity || "Common")}</span>${earned ? ' <span class="pill ok">Earned</span>' : ""}</div>
        <div class="muted small">${esc(badge.description || "")}</div>
        ${kind === "invite" ? progressBar(progress) : ""}
        ${hint}
      </div>
    </div>`;
  }

  function setTab(tab) {
    activeTab = tab || "feedback";
    document.querySelectorAll("#communityTabs .tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.ctab === activeTab);
    });
    loadTab(activeTab);
  }

  function open(tab) {
    if (!state.me) return;
    $("mobileMenu").classList.add("hidden");
    $("communityModal").classList.remove("hidden");
    setTab(tab || activeTab);
  }

  function close() {
    $("communityModal").classList.add("hidden");
  }

  async function loadTab(tab) {
    const seq = ++tabSeq;
    const body = $("communityBody");
    if (!body) return;
    body.innerHTML = '<div class="muted small" style="padding:12px">Loading…</div>';
    try {
      if (tab === "feedback") {
        const data = await api("/community/feedback");
        if (seq !== tabSeq) return;
        renderFeedback(data);
      } else if (tab === "polls") {
        const data = await api("/community/polls");
        if (seq !== tabSeq) return;
        renderPolls(data);
      } else if (tab === "updates") {
        const data = await api("/community/updates");
        if (seq !== tabSeq) return;
        renderUpdates(data);
      } else {
        const data = await api("/community/me");
        if (seq !== tabSeq) return;
        renderBadges(data);
      }
    } catch (e) {
      if (seq !== tabSeq) return;
      body.innerHTML = `<div class="error">${esc((CA.friendly && CA.friendly(e)) || e.message || "Could not load community data.")}</div>`;
    }
  }

  function renderFeedback(data) {
    const body = $("communityBody");
    const categories = data.categories || {};
    const categoryOptions = Object.entries(categories).map(([key, label]) =>
      `<option value="${esc(key)}">${esc(label)}</option>`).join("");
    const suggestions = data.suggestions || [];
    body.innerHTML = `
      <form id="communityFeedbackForm" class="community-form">
        <div class="row-between">
          <h3>💡 Suggest an improvement</h3>
          <span class="pill accent">Early feedback program</span>
        </div>
        <input id="communityFeedbackTitle" maxlength="160" placeholder="What should we improve?" autocomplete="off">
        <div class="form-row">
          <select id="communityFeedbackCategory">${categoryOptions}</select>
        </div>
        <textarea id="communityFeedbackBody" rows="4" maxlength="3000" placeholder="Describe the idea, the problem it solves, or how it should feel."></textarea>
        <div><button class="primary" type="submit">Post suggestion</button></div>
      </form>
      <div class="community-list-head"><h3>Community suggestions</h3><span class="muted tiny">${suggestions.length} total</span></div>
      <div class="feedback-list">
        ${suggestions.length ? suggestions.map((item) => `
          <div class="feedback-card">
            <button class="feedback-vote ${item.voted ? "voted" : ""}" data-feedback-vote="${esc(item.id)}" title="${item.voted ? "Remove upvote" : "Upvote"}">
              <span>▲</span><b>${item.votes || 0}</b>
            </button>
            <div class="feedback-main">
              <div class="feedback-head">
                <span class="feedback-title">${esc(item.title)}</span>
                <span class="pill ${STATUS_CLASS[item.status] || "accent"}">${esc(item.status_label || item.status)}</span>
                ${item.is_mine ? '<span class="pill accent">Yours</span>' : ""}
              </div>
              <div class="muted tiny">by @${esc(item.author?.username || "unknown")} · ${esc(item.category_label || item.category)} · ${esc(fmtDate(item.created_at))}</div>
              <div class="feedback-body">${esc(item.body || "").replace(/\n/g, "<br>")}</div>
              ${item.admin_note ? `<div class="feedback-note"><b>Admin update:</b> ${esc(item.admin_note)}</div>` : ""}
            </div>
          </div>`).join("") : '<div class="muted small" style="padding:12px">No suggestions yet. Be the first to share an idea.</div>'}
      </div>`;
    const form = $("communityFeedbackForm");
    form.onsubmit = async (event) => {
      event.preventDefault();
      const title = $("communityFeedbackTitle").value.trim();
      const text = $("communityFeedbackBody").value.trim();
      const category = $("communityFeedbackCategory").value;
      if (title.length < 4) { toast("Add a slightly longer title.", "error"); return; }
      if (!text) { toast("Describe your suggestion.", "error"); return; }
      const button = form.querySelector("button[type=submit]");
      button.disabled = true;
      try {
        await api("/community/feedback", { method: "POST", body: { title, body: text, category } });
        toast("Suggestion posted. Thanks!");
        loadTab("feedback");
      } catch (e) { fail(e); }
      finally { button.disabled = false; }
    };
    body.querySelectorAll("[data-feedback-vote]").forEach((button) => {
      button.onclick = async () => {
        button.disabled = true;
        try {
          await api(`/community/feedback/${button.dataset.feedbackVote}/vote`, { method: "POST", body: {} });
          loadTab("feedback");
        } catch (e) { fail(e); button.disabled = false; }
      };
    });
  }

  function renderPolls(data) {
    const body = $("communityBody");
    const polls = data.polls || [];
    body.innerHTML = `
      <div class="community-list-head"><h3>🗳 Community polls</h3><span class="muted tiny">Vote on what we build next</span></div>
      <div class="poll-list">
        ${polls.length ? polls.map((poll) => `
          <div class="poll-card ${poll.is_open ? "" : "closed"}">
            <div class="poll-head">
              <div class="poll-question">${esc(poll.question)}</div>
              <span class="pill ${poll.is_open ? "ok" : "danger"}">${poll.is_open ? "Open" : "Closed"}</span>
            </div>
            ${poll.description ? `<div class="muted small">${esc(poll.description)}</div>` : ""}
            <div class="poll-options">
              ${(poll.options || []).map((option) => `
                <label class="poll-option ${poll.my_vote === option.id ? "chosen" : ""}">
                  <input type="radio" name="poll-${esc(poll.id)}" value="${esc(option.id)}" ${poll.my_vote === option.id ? "checked" : ""} ${poll.is_open ? "" : "disabled"}>
                  <span class="poll-option-text">${esc(option.text)}</span>
                  <span class="poll-option-count">${option.votes || 0} · ${option.percent || 0}%</span>
                  <span class="poll-option-bar"><span style="width:${option.percent || 0}%"></span></span>
                </label>`).join("")}
            </div>
            <div class="poll-footer">
              <span class="muted tiny">${poll.total_votes || 0} vote${poll.total_votes === 1 ? "" : "s"}${poll.my_vote ? " · you voted" : ""}</span>
              ${poll.is_open ? `<button class="primary" data-poll-vote="${esc(poll.id)}">Vote</button>` : ""}
            </div>
          </div>`).join("") : '<div class="muted small" style="padding:12px">No polls right now. Check back soon.</div>'}
      </div>`;
    body.querySelectorAll("[data-poll-vote]").forEach((button) => {
      button.onclick = async () => {
        const pollId = button.dataset.pollVote;
        const picked = body.querySelector(`input[name="poll-${CSS.escape(pollId)}"]:checked`);
        if (!picked) { toast("Pick an option first.", "error"); return; }
        button.disabled = true;
        try {
          await api(`/community/polls/${pollId}/vote`, { method: "POST", body: { option_id: picked.value } });
          toast("Vote recorded.");
          loadTab("polls");
        } catch (e) { fail(e); button.disabled = false; }
      };
    });
  }

  function renderUpdates(data) {
    const body = $("communityBody");
    const updates = data.updates || [];
    body.innerHTML = `
      <div class="community-list-head"><h3>📣 Weekly updates</h3><span class="muted tiny">What changed recently</span></div>
      <div class="update-list">
        ${updates.length ? updates.map((item) => `
          <article class="update-card">
            <div class="update-meta"><span class="pill accent">${esc(item.week_of || "Weekly update")}</span><span class="muted tiny">${esc(fmtDate(item.published_at || item.created_at))}</span></div>
            <h3>${esc(item.title)}</h3>
            <div class="update-body">${esc(item.body || "").replace(/\n/g, "<br>")}</div>
          </article>`).join("") : '<div class="muted small" style="padding:12px">No weekly updates yet. Admins can publish the first one from the Community admin tab.</div>'}
      </div>`;
  }

  function renderBadges(data) {
    const body = $("communityBody");
    const early = data.early_access || {};
    const invites = data.invites || {};
    const next = invites.next_badge;
    const badges = data.badges || [];
    const latest = data.latest_update;
    const earlyPct = early.limit ? Math.min(100, ((early.claimed || 0) / early.limit) * 100) : 0;
    body.innerHTML = `
      <div class="community-hero">
        <div class="community-hero-main">
          <div class="community-hero-kicker">Early access</div>
          <div class="community-hero-title">${early.is_early_member ? "You're an Early Member!" : "The first 50 members"}</div>
          <div class="muted small">${early.claimed || 0} of ${early.limit || 50} Early Member badges claimed.</div>
          <div class="community-progress"><span style="width:${earlyPct}%"></span></div>
        </div>
        <div class="community-hero-side">
          <div><b>${invites.accepted || 0}</b> accepted friend invite${invites.accepted === 1 ? "" : "s"}</div>
          <div class="muted tiny">${next ? `Next reward: ${esc(next.name)} — ${next.remaining} more` : "All invite badges unlocked!"}</div>
        </div>
      </div>
      <div class="community-list-head"><h3>🏅 Badge collection</h3><span class="muted tiny">${badges.filter((b) => b.earned).length} earned</span></div>
      <div class="badge-grid">${badges.map(badgeCard).join("") || '<div class="muted small" style="padding:12px">No badges available yet.</div>'}</div>
      <div class="community-note">Invite rewards count accepted friend requests you send. Early Member is reserved for the first 50 accounts.</div>
      ${latest ? `<div class="community-list-head"><h3>Latest update</h3><button class="mini" id="communityOpenUpdates">See all</button></div>
        <article class="update-card"><div class="update-meta"><span class="pill accent">${esc(latest.week_of || "Weekly update")}</span></div><h3>${esc(latest.title)}</h3><div class="update-body">${esc(latest.body || "").replace(/\n/g, "<br>")}</div></article>` : ""}`;
    const seeAll = $("communityOpenUpdates");
    if (seeAll) seeAll.onclick = () => setTab("updates");
  }

  /* ---------------- admin ---------------- */

  async function admin() {
    adminSection = adminSection || "badges";
    $("adminBody").innerHTML = '<div class="muted small" style="padding:12px">Loading community programs…</div>';
    try {
      adminData = await api("/admin/community");
      renderAdmin();
    } catch (e) {
      $("adminBody").innerHTML = `<div class="error">${esc((CA.friendly && CA.friendly(e)) || e.message || "Could not load community programs.")}</div>`;
    }
  }

  async function reloadAdmin() {
    try {
      adminData = await api("/admin/community");
      renderAdmin();
    } catch (e) { fail(e); }
  }

  function renderAdmin() {
    const sections = [
      ["badges", "Badges"], ["feedback", "Feedback"],
      ["polls", "Polls"], ["updates", "Weekly updates"],
    ];
    $("adminBody").innerHTML = `
      <div class="admin-tabs community-admin-tabs" id="communityAdminTabs">
        ${sections.map(([key, label]) => `<button class="tab ${key === adminSection ? "active" : ""}" data-cact="${key}">${label}</button>`).join("")}
      </div>
      <div id="communityAdminBody"></div>`;
    document.querySelectorAll("#communityAdminTabs .tab").forEach((button) => {
      button.onclick = () => {
        adminSection = button.dataset.cact;
        renderAdmin();
      };
    });
    renderAdminSection();
  }

  function renderAdminSection() {
    const box = $("communityAdminBody");
    if (!box) return;
    if (adminSection === "feedback") return adminFeedback(box);
    if (adminSection === "polls") return adminPolls(box);
    if (adminSection === "updates") return adminUpdates(box);
    return adminBadges(box);
  }

  function adminBadges(box) {
    const badges = adminData?.badges || [];
    const users = adminData?.users || [];
    const rarities = adminData?.rarities || ["common", "rare", "epic", "legendary"];
    box.innerHTML = `
      <div class="community-admin-grid">
        <section class="community-admin-panel">
          <h3>Create a badge</h3>
          <div class="form-col">
            <input id="badgeName" maxlength="40" placeholder="Badge name, e.g. Bug Hunter">
            <input id="badgeDesc" maxlength="255" placeholder="Short description">
            <div class="form-row">
              <label class="color-field">Colour <input id="badgeColor" type="color" value="#00e0ff"></label>
              <label>Rarity
                <select id="badgeRarity">${rarities.map((r) => `<option value="${esc(r)}">${esc(RARITY_LABELS[r] || r)}</option>`).join("")}</select>
              </label>
            </div>
            <button class="primary" id="badgeCreate">Create + generate pixel art</button>
            <div class="muted tiny">Every new badge gets a random mirrored pixel-art emblem.</div>
          </div>
        </section>
        <section class="community-admin-panel">
          <h3>Grant or revoke</h3>
          <div class="form-col">
            <select id="badgeGrantBadge">${badges.map((b) => `<option value="${esc(b.id)}">${esc(b.name)}</option>`).join("")}</select>
            <select id="badgeGrantUser">${users.map((u) => `<option value="${esc(u.id)}">${esc(u.username)}${u.deactivated ? " (deactivated)" : ""}</option>`).join("")}</select>
            <div class="actions">
              <button class="primary" id="badgeGrant">Grant badge</button>
              <button class="mini danger" id="badgeRevoke">Revoke selected</button>
            </div>
            <div class="muted tiny">Automatic badges stay rule-based, but admins can still grant or revoke them manually.</div>
          </div>
        </section>
      </div>
      <div class="badge-admin-list">
        ${badges.length ? badges.map((badge) => `
          <div class="badge-admin-card">
            <div class="badge-admin-art">${pixelBadge(badge)}</div>
            <div class="badge-admin-main">
              <div class="badge-card-title">${esc(badge.name)}
                <span class="pill ${badge.auto_award ? "accent" : ""}">${badge.auto_award ? "Auto" : "Manual"}</span>
                <span class="pill">${esc(RARITY_LABELS[badge.rarity] || badge.rarity)}</span>
                ${badge.active ? "" : '<span class="pill danger">Disabled</span>'}
              </div>
              <div class="muted tiny">${esc(badge.description || "")} · ${badge.user_count || 0} holder${badge.user_count === 1 ? "" : "s"}</div>
              <div class="badge-holders">
                ${(badge.holders || []).length ? badge.holders.map((holder) => `<span class="badge-holder">${esc(holder.username)} <button class="mini danger" data-badge-revoke="${esc(badge.id)}" data-user-id="${esc(holder.user_id)}" title="Revoke">×</button></span>`).join("") : '<span class="muted tiny">No holders yet.</span>'}
              </div>
              <div class="actions">
                <button class="mini" data-badge-randomize="${esc(badge.id)}">Randomize art</button>
                <button class="mini" data-badge-toggle="${esc(badge.id)}">${badge.active ? "Disable" : "Enable"}</button>
                ${badge.auto_award ? "" : `<button class="mini danger" data-badge-delete="${esc(badge.id)}">Delete</button>`}
              </div>
            </div>
          </div>`).join("") : '<div class="muted small" style="padding:12px">No badges yet.</div>'}
      </div>`;
    $("badgeCreate").onclick = async () => {
      const name = $("badgeName").value.trim();
      const description = $("badgeDesc").value.trim();
      if (name.length < 2) { toast("Badge name must be at least 2 characters.", "error"); return; }
      const button = $("badgeCreate");
      button.disabled = true;
      try {
        await api("/admin/community/badges", { method: "POST", body: {
          name, description, color: $("badgeColor").value, rarity: $("badgeRarity").value,
        } });
        toast("Badge created with new pixel art.");
        reloadAdmin();
      } catch (e) { fail(e); button.disabled = false; }
    };
    $("badgeGrant").onclick = async () => {
      const badgeId = $("badgeGrantBadge").value;
      const userId = $("badgeGrantUser").value;
      if (!badgeId || !userId) return;
      try {
        await api(`/admin/community/badges/${badgeId}/grant/${userId}`, { method: "POST", body: {} });
        toast("Badge granted.");
        reloadAdmin();
      } catch (e) { fail(e); }
    };
    $("badgeRevoke").onclick = async () => {
      const badgeId = $("badgeGrantBadge").value;
      const userId = $("badgeGrantUser").value;
      if (!badgeId || !userId) return;
      try {
        await api(`/admin/community/badges/${badgeId}/grant/${userId}`, { method: "DELETE" });
        toast("Badge revoked.");
        reloadAdmin();
      } catch (e) { fail(e); }
    };
    box.querySelectorAll("[data-badge-randomize]").forEach((button) => {
      button.onclick = async () => {
        try {
          await api(`/admin/community/badges/${button.dataset.badgeRandomize}/randomize`, { method: "POST", body: {} });
          toast("New pixel art generated.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
    box.querySelectorAll("[data-badge-toggle]").forEach((button) => {
      button.onclick = async () => {
        const badge = badges.find((b) => b.id === button.dataset.badgeToggle);
        if (!badge) return;
        try {
          await api(`/admin/community/badges/${badge.id}`, { method: "PATCH", body: { active: !badge.active } });
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
    box.querySelectorAll("[data-badge-delete]").forEach((button) => {
      button.onclick = async () => {
        if (!confirm("Delete this badge? It will be removed from every profile.")) return;
        try {
          await api(`/admin/community/badges/${button.dataset.badgeDelete}`, { method: "DELETE" });
          toast("Badge deleted.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
    box.querySelectorAll("[data-badge-revoke]").forEach((button) => {
      button.onclick = async () => {
        try {
          await api(`/admin/community/badges/${button.dataset.badgeRevoke}/grant/${button.dataset.userId}`, { method: "DELETE" });
          toast("Badge revoked.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
  }

  function statusOptions(selected) {
    return Object.entries(adminData?.statuses || {}).map(([key, label]) =>
      `<option value="${esc(key)}"${key === selected ? " selected" : ""}>${esc(label)}</option>`).join("");
  }

  function adminFeedback(box) {
    const items = adminData?.feedback || [];
    box.innerHTML = `<div class="feedback-admin-list">
      ${items.length ? items.map((item) => `
        <div class="feedback-admin-card">
          <div class="feedback-head">
            <span class="feedback-title">${esc(item.title)}</span>
            <span class="pill ${STATUS_CLASS[item.status] || "accent"}">${esc(item.status_label || item.status)}</span>
            <span class="muted tiny">▲ ${item.votes || 0} · @${esc(item.author?.username || "unknown")}</span>
          </div>
          <div class="muted tiny">${esc(item.category_label || item.category)} · ${esc(fmtDate(item.created_at))}</div>
          <div class="feedback-body">${esc(item.body || "").replace(/\n/g, "<br>")}</div>
          <div class="admin-inline">
            <select data-fb-status="${esc(item.id)}">${statusOptions(item.status)}</select>
            <input data-fb-note="${esc(item.id)}" value="${esc(item.admin_note || "")}" placeholder="Admin note (shown to the author)">
            <button class="primary" data-fb-save="${esc(item.id)}">Save</button>
            <button class="mini danger" data-fb-delete="${esc(item.id)}">Delete</button>
          </div>
        </div>`).join("") : '<div class="muted small" style="padding:12px">No feedback suggestions yet.</div>'}
    </div>`;
    box.querySelectorAll("[data-fb-save]").forEach((button) => {
      button.onclick = async () => {
        const id = button.dataset.fbSave;
        try {
          await api(`/admin/community/feedback/${id}`, { method: "PATCH", body: {
            status: box.querySelector(`[data-fb-status="${CSS.escape(id)}"]`).value,
            admin_note: box.querySelector(`[data-fb-note="${CSS.escape(id)}"]`).value,
          } });
          toast("Feedback updated.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
    box.querySelectorAll("[data-fb-delete]").forEach((button) => {
      button.onclick = async () => {
        if (!confirm("Delete this suggestion?")) return;
        try {
          await api(`/admin/community/feedback/${button.dataset.fbDelete}`, { method: "DELETE" });
          toast("Suggestion deleted.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
  }

  function adminPolls(box) {
    const polls = adminData?.polls || [];
    box.innerHTML = `
      <section class="community-admin-panel">
        <h3>Create a poll</h3>
        <div class="form-col">
          <input id="pollQuestion" maxlength="255" placeholder="Question, e.g. Which feature next?">
          <textarea id="pollDescription" rows="2" placeholder="Optional context"></textarea>
          <textarea id="pollOptions" rows="4" placeholder="One option per line"></textarea>
          <button class="primary" id="pollCreate">Publish poll</button>
        </div>
      </section>
      <div class="poll-admin-list">
        ${polls.length ? polls.map((poll) => `
          <div class="poll-card ${poll.is_open ? "" : "closed"}">
            <div class="poll-head">
              <div class="poll-question">${esc(poll.question)}</div>
              <span class="pill ${poll.is_open ? "ok" : "danger"}">${poll.is_open ? "Open" : "Closed"}</span>
            </div>
            <div class="muted small">${esc(poll.description || "")}</div>
            <div class="poll-admin-results">
              ${(poll.options || []).map((option) => `<div class="poll-admin-result"><span>${esc(option.text)}</span><b>${option.votes || 0} · ${option.percent || 0}%</b></div>`).join("")}
            </div>
            <div class="actions">
              <button class="mini" data-poll-toggle="${esc(poll.id)}">${poll.active ? "Close poll" : "Reopen poll"}</button>
              <button class="mini danger" data-poll-delete="${esc(poll.id)}">Delete</button>
            </div>
          </div>`).join("") : '<div class="muted small" style="padding:12px">No polls yet.</div>'}
      </div>`;
    $("pollCreate").onclick = async () => {
      const question = $("pollQuestion").value.trim();
      const options = $("pollOptions").value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
      if (question.length < 4) { toast("Add a poll question.", "error"); return; }
      if (options.length < 2) { toast("Add at least two options.", "error"); return; }
      const button = $("pollCreate");
      button.disabled = true;
      try {
        await api("/admin/community/polls", { method: "POST", body: {
          question, description: $("pollDescription").value.trim(), options,
        } });
        toast("Poll published.");
        reloadAdmin();
      } catch (e) { fail(e); button.disabled = false; }
    };
    box.querySelectorAll("[data-poll-toggle]").forEach((button) => {
      button.onclick = async () => {
        const poll = polls.find((p) => p.id === button.dataset.pollToggle);
        if (!poll) return;
        try {
          await api(`/admin/community/polls/${poll.id}`, { method: "PATCH", body: { active: !poll.active } });
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
    box.querySelectorAll("[data-poll-delete]").forEach((button) => {
      button.onclick = async () => {
        if (!confirm("Delete this poll and its votes?")) return;
        try {
          await api(`/admin/community/polls/${button.dataset.pollDelete}`, { method: "DELETE" });
          toast("Poll deleted.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
  }

  function adminUpdates(box) {
    const updates = adminData?.updates || [];
    box.innerHTML = `
      <section class="community-admin-panel">
        <h3>Write a weekly update</h3>
        <div class="form-col">
          <input id="updateTitle" maxlength="160" placeholder="Title, e.g. Badges, polls and a faster app">
          <input id="updateWeek" maxlength="32" placeholder="Week label, e.g. Week of Nov 17">
          <textarea id="updateBody" rows="5" placeholder="What changed this week?"></textarea>
          <label class="check-row"><input type="checkbox" id="updatePublish"> Publish now and notify everyone</label>
          <button class="primary" id="updateCreate">Save update</button>
        </div>
      </section>
      <div class="update-admin-list">
        ${updates.length ? updates.map((item) => `
          <article class="update-admin-card">
            <div class="update-meta">
              <span class="pill ${item.published ? "ok" : "warn"}">${item.published ? "Published" : "Draft"}</span>
              <span class="muted tiny">${esc(item.week_of || "No week label")} · ${esc(fmtDate(item.published_at || item.created_at))}</span>
            </div>
            <h3>${esc(item.title)}</h3>
            <div class="update-body">${esc(item.body || "").replace(/\n/g, "<br>")}</div>
            <div class="actions">
              <button class="mini" data-update-toggle="${esc(item.id)}">${item.published ? "Unpublish" : "Publish + notify"}</button>
              <button class="mini danger" data-update-delete="${esc(item.id)}">Delete</button>
            </div>
          </article>`).join("") : '<div class="muted small" style="padding:12px">No weekly updates yet.</div>'}
      </div>`;
    $("updateCreate").onclick = async () => {
      const title = $("updateTitle").value.trim();
      if (title.length < 3) { toast("Add an update title.", "error"); return; }
      const button = $("updateCreate");
      button.disabled = true;
      try {
        await api("/admin/community/updates", { method: "POST", body: {
          title, week_of: $("updateWeek").value.trim(), body: $("updateBody").value.trim(),
          published: $("updatePublish").checked,
        } });
        toast($("updatePublish").checked ? "Weekly update published." : "Draft saved.");
        reloadAdmin();
      } catch (e) { fail(e); button.disabled = false; }
    };
    box.querySelectorAll("[data-update-toggle]").forEach((button) => {
      button.onclick = async () => {
        const update = updates.find((u) => u.id === button.dataset.updateToggle);
        if (!update) return;
        try {
          await api(`/admin/community/updates/${update.id}`, { method: "PATCH", body: { published: !update.published } });
          toast(update.published ? "Update unpublished." : "Update published and everyone notified.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
    box.querySelectorAll("[data-update-delete]").forEach((button) => {
      button.onclick = async () => {
        if (!confirm("Delete this weekly update?")) return;
        try {
          await api(`/admin/community/updates/${button.dataset.updateDelete}`, { method: "DELETE" });
          toast("Update deleted.");
          reloadAdmin();
        } catch (e) { fail(e); }
      };
    });
  }

  document.querySelectorAll("#communityTabs .tab").forEach((button) => {
    button.onclick = () => setTab(button.dataset.ctab);
  });
  $("communityClose").onclick = close;
  $("communityModal").onclick = (event) => {
    if (event.target === $("communityModal")) close();
  };

  window.ChatAppCommunity = {
    open,
    close,
    badgesHtml,
    pixelBadge,
    admin,
  };
})();
