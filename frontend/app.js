const state = {
  theme: localStorage.getItem("novamind_theme") || "light",
  token: localStorage.getItem("novamind_token") || "",
  user: null,
  route: (location.hash || "#/chat").slice(2),
  conversations: [],
  currentConversationId: null,
  messages: [],
  concepts: [],
  mockTest: "",
  studyPlans: [],
  journalEntries: []
};

const routeIcons = {
  chat: "💬",
  calendar: "🗓️",
  mockTest: "📄",
  planner: "📅",
  journal: "📓",
  settings: "⚙️"
};

const routes = ["chat", "calendar", "mockTest", "planner", "journal", "settings"];

function authHeaders() {
  return state.token ? { Authorization: `Bearer ${state.token}` } : {};
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(),
      ...(options.headers || {}),
    },
  });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data.detail) message = data.detail;
    } catch (_) {}
    throw new Error(message);
  }
  if (res.status === 204) return null;
  return res.json();
}

function setToken(token) {
  state.token = token || "";
  if (state.token) localStorage.setItem("novamind_token", state.token);
  else localStorage.removeItem("novamind_token");
}

function escapeHtml(value) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function cleanDisplayText(value) {
  const raw = String(value || "");
  return raw
    .replaceAll("###", "")
    .replaceAll("##", "")
    .replaceAll("**", "")
    .replace(/\n{3,}/g, "\n\n")
    .replace(/\n(\d+\.\s)/g, "\n\n$1")
    .trim();
}

function renderAssistantContent(raw) {
  const safe = escapeHtml(raw || "");
  const lines = safe.split("\n");
  let html = "";
  let inList = false;

  const closeList = () => {
    if (inList) {
      html += "</ul>";
      inList = false;
    }
  };

  for (const lineRaw of lines) {
    const line = lineRaw.trim();
    if (!line) {
      closeList();
      continue;
    }

    if (line.startsWith("### ")) {
      closeList();
      html += `<h3 style="margin:0 0 8px 0; font-size:16px;">${line.slice(4)}</h3>`;
      continue;
    }

    if (line.startsWith("## ")) {
      closeList();
      html += `<h3 style="margin:0 0 8px 0; font-size:16px;">${line.slice(3)}</h3>`;
      continue;
    }

    if (line.startsWith("- ")) {
      if (!inList) {
        html += `<ul style="margin:8px 0 0 18px; padding:0; line-height:1.6;">`;
        inList = true;
      }
      html += `<li>${line.slice(2)}</li>`;
      continue;
    }

    closeList();
    const withBold = line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    html += `<p style="margin:0 0 8px 0; line-height:1.6;">${withBold}</p>`;
  }

  closeList();
  return html || `<p style="margin:0;">${safe}</p>`;
}

function shell(content) {
  const isAuthed = Boolean(state.user);
  const nav = routes.map((r) => {
    const icon = routeIcons[r] || "📌";
    let label = r[0].toUpperCase() + r.slice(1);
    if (r === "planner") label = "Study Planner";
    if (r === "mockTest") label = "Mock Test";
    if (r === "chat") label = "AI Study Helper";
    return `<button class="nav-btn ${state.route === r ? "active" : ""}" data-nav="${r}">
      <span>${icon}</span> ${label}
    </button>`;
  }).join("");
  
  return `
    <div class="app">
      <aside class="sidebar">
        <div class="brand" onclick="location.hash='#/home'" style="cursor: pointer;" title="Go to Dashboard">NovaMind</div>
        <div class="tagline">AI Study Companion</div>
        <nav class="nav">${nav}</nav>
        <div class="sidebar-actions">
          <button class="secondary" id="themeToggleBtn">${state.theme === "dark" ? "☀️ Light Mode" : "🌙 Dark Mode"}</button>
          ${isAuthed ? `<button class="secondary" id="logoutBtn">Logout</button>` : ""}
          <div class="small muted" style="text-align: center;">${isAuthed ? `${escapeHtml(state.user.name)}` : "Not logged in"}</div>
        </div>
      </aside>
      <main class="main">
        ${content}
      </main>
    </div>`;
}

function authView() {
  return `
    <div class="content-area" style="display: flex; align-items: center; justify-content: center;">
      <div class="panel" style="width: 100%; max-width: 400px;">
        <h2 class="card-title" style="text-align: center; margin-bottom: 8px;">Welcome Back</h2>
        <p class="muted" style="text-align: center; margin-bottom: 24px; font-size: 13px;">Login or create an account to continue.</p>
        
        <label>Name (for register)</label><input id="regName" placeholder="Alex" />
        <label>Email</label><input id="authEmail" type="email" placeholder="you@example.com" />
        <label>Password</label><input id="authPassword" type="password" placeholder="••••••••" />
        
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 16px;">
          <button class="primary" id="loginBtn">Login</button>
          <button class="secondary" id="registerBtn">Register</button>
        </div>
        <p id="authMsg" class="small muted" style="text-align: center; margin-top: 16px; color: var(--danger);"></p>
      </div>
    </div>`;
}

function chatView() {
  const convList = state.conversations
    .map((c) => `
      <div style="display:flex; gap:6px; align-items:center;">
        <button class="nav-btn ${c.id === state.currentConversationId ? "active" : ""}" data-conv="${c.id}" style="flex:1;">${escapeHtml(c.title)}</button>
        <button class="secondary rename-conv-btn" data-conv-rename="${c.id}" style="padding:4px 8px; font-size:11px;">Rename</button>
      </div>
    `)
    .join("");

  const messages = state.messages
    .map((m) => `
      <div class="msg-wrapper ${m.role}">
        <div class="msg ${m.role}">${
          m.role === "assistant" ? renderAssistantContent(m.content) : escapeHtml(m.content)
        }</div>
      </div>
    `)
    .join("");

  return `
    <div style="display: flex; height: 100%; width: 100%;">
      <div style="flex: 1; display: flex; flex-direction: column; background: var(--muted);">
        <div class="header" style="padding: 16px 24px; border-bottom: 1px solid var(--border); margin: 0; background: var(--card);">
          <h2>AI Study Helper</h2>
          ${state.currentConversationId ? `<button class="danger" id="deleteConvBtn">Delete</button>` : ""}
        </div>
        
        <div id="messagesBox" class="content-area" style="flex: 1;">
          <div class="chat-container">
            ${messages || `<div class="msg-wrapper assistant"><div class="msg assistant">Hi there! Select a conversation or create a new one to start chatting.</div></div>`}
          </div>
        </div>
        
        <div class="chat-input-area">
          <div class="chat-input-box">
            <textarea id="messageInput" placeholder="Type a message..."></textarea>
            <button id="micBtn" class="secondary" title="Speech to Text" style="width:36px; height:36px; padding:0; display:flex; align-items:center; justify-content:center;">🎤</button>
            <button id="sendBtn">➤</button>
          </div>
        </div>
      </div>
      
      <div class="panel" style="width: 240px; margin: 16px; display: flex; flex-direction: column; padding: 16px;">
        <h3 class="card-title" style="font-size: 14px;">Conversations</h3>
        <div class="row" style="margin-bottom: 12px;">
          <input id="newConvTitle" placeholder="New chat..." style="margin-bottom: 0;" />
          <button class="primary" id="newConvBtn" style="padding: 4px 8px;">➕</button>
        </div>
        <div class="list" style="flex:1; overflow-y:auto; gap: 4px;">
          ${convList || `<p class="small muted">No conversations yet.</p>`}
        </div>
      </div>
    </div>`;
}

function plannerView() {
  const plans = state.studyPlans.map(plan => {
    const topicsHtml = plan.topics.map(t => `
      <div style="padding: 12px; border: 1px solid var(--border); border-radius: var(--radius); margin-top: 8px; background: var(--background);">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
          <h4 style="margin:0; font-size: 13px;">${escapeHtml(t.title)}</h4>
          <button class="danger icon-btn delete-topic-btn" data-topic="${t.id}" style="padding: 2px 6px; font-size:11px;">Delete</button>
        </div>
        <div style="font-size: 11px; color: var(--muted-foreground); display: flex; gap: 12px; flex-wrap: wrap;">
          ${(t.links && t.links.length) ? `<span>▶️ ${t.links.map((l, i) => `<a href="${escapeHtml(l)}" target="_blank" style="color:var(--primary); text-decoration:none;">Link ${i+1}</a>`).join(", ")}</span>` : ``}
          ${t.localPdf ? `<span>📄 <a href="${escapeHtml(t.localPdf.url)}" target="_blank" style="color:var(--primary); text-decoration:none;">${escapeHtml(t.localPdf.name)}</a></span>` : ``}
          ${(!t.links?.length && !t.localPdf) ? `<span>▶️ No Links/PDF</span>` : ``}
          <span>🗓️ Start: ${escapeHtml(t.startDate || 'N/A')}</span>
          <span>🏁 End: ${escapeHtml(t.endDate || 'N/A')}</span>
        </div>
      </div>
    `).join("");

    return `
      <div class="panel" style="margin-bottom: 24px;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px;">
          <h3 class="card-title" style="margin:0; font-size: 16px;">${escapeHtml(plan.subject)}</h3>
          <button class="danger icon-btn delete-subject-btn" data-subject="${plan.id}" style="padding: 4px 8px; font-size:11px;">Delete Subject</button>
        </div>
        
        <div style="margin-bottom: 16px; padding: 12px; background: var(--muted); border-radius: var(--radius);">
          <div style="font-size: 12px; font-weight: 600; margin-bottom: 8px;">Add New Topic</div>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 8px;">
            <div>
              <label>Topic Name</label>
              <input id="topicName_${plan.id}" placeholder="e.g. Eigenvectors" style="margin:0;" />
            </div>
            <div>
              <label>Lecture YouTube Links</label>
              <input id="topicLinks_${plan.id}" placeholder="Paste URLs separated by commas" style="margin:0;" />
            </div>
            <div>
              <label>Start Date</label>
              <input type="date" id="topicStart_${plan.id}" style="margin:0;" />
            </div>
            <div>
              <label>End Date</label>
              <input type="date" id="topicEnd_${plan.id}" style="margin:0;" />
            </div>
            <div style="grid-column: 1 / -1;">
              <label>Local PDF (optional)</label>
              <input type="file" id="topicPdfFile_${plan.id}" accept=".pdf" style="margin:0;" />
            </div>
          </div>
          <div style="text-align: right;">
            <button class="secondary add-topic-btn" data-subject="${plan.id}" style="font-size: 11px; padding: 4px 12px;">+ Add Topic</button>
          </div>
        </div>
        
        <div class="list">
          ${topicsHtml || `<p class="small muted" style="margin:0;">No topics added yet.</p>`}
        </div>
      </div>
    `;
  }).join("");

  return `
    <div class="content-area">
      <div class="header">
        <h2>Study Planner</h2>
      </div>
      <div style="max-width: 700px; margin: 0 auto; width: 100%;">
        <div class="panel" style="margin-bottom: 24px;">
          <div class="row" style="align-items: flex-end;">
            <div class="col">
              <label>New Subject</label>
              <input id="newSubjectTitle" placeholder="e.g. Computer Science" style="margin:0;" />
            </div>
            <button class="primary" id="addSubjectBtn" style="height: 36px;">Create Subject</button>
          </div>
        </div>
        <div>
          ${plans || `<p class="muted" style="text-align:center;">No subjects yet. Create one above to get started!</p>`}
        </div>
      </div>
    </div>`;
}

function calendarView() {
  const now = new Date();
  const year = now.getFullYear();
  const month = now.getMonth();
  
  const firstDay = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  
  const events = [];
  state.studyPlans.forEach(plan => {
    plan.topics.forEach(t => {
      if (t.startDate && t.endDate) {
        events.push({ title: t.title, subject: plan.subject, start: new Date(t.startDate), end: new Date(t.endDate) });
      }
    });
  });

  const monthNames = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  
  let gridHtml = ``;
  const daysOfWeek = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  daysOfWeek.forEach(d => gridHtml += `<div class="calendar-header-cell">${d}</div>`);
  
  for (let i = 0; i < firstDay; i++) {
    gridHtml += `<div class="calendar-cell empty"></div>`;
  }
  
  for (let day = 1; day <= daysInMonth; day++) {
    const currentDate = new Date(year, month, day);
    const dayEvents = events.filter(e => {
      const eStart = new Date(e.start.getFullYear(), e.start.getMonth(), e.start.getDate());
      const eEnd = new Date(e.end.getFullYear(), e.end.getMonth(), e.end.getDate());
      return currentDate >= eStart && currentDate <= eEnd;
    });
    
    const eventsHtml = dayEvents.map(e => `<div class="calendar-event" title="${escapeHtml(e.subject)}: ${escapeHtml(e.title)}">${escapeHtml(e.title)}</div>`).join("");
    
    gridHtml += `
      <div class="calendar-cell">
        <div class="calendar-date">${day}</div>
        ${eventsHtml}
      </div>
    `;
  }
  
  return `
    <div class="content-area">
      <div class="header">
        <h2>Calendar</h2>
      </div>
      <div class="panel" style="padding: 24px; max-width: 800px; margin: 0 auto; width: 100%;">
        <h3 class="card-title" style="text-align: center; margin-bottom: 24px;">${monthNames[month]} ${year}</h3>
        <div class="calendar-grid">
          ${gridHtml}
        </div>
      </div>
    </div>`;
}

function mockTestView() {
  const plannerTopics = [];
  for (const subject of state.studyPlans || []) {
    for (const topic of subject.topics || []) {
      if (topic && topic.title) {
        plannerTopics.push(`${subject.subject} - ${topic.title}`);
      }
    }
  }
  const topicOptions = plannerTopics
    .map((t) => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`)
    .join("");

  return `
    <div class="content-area">
      <div class="header"><h2>Mock Test</h2></div>
      <div class="panel" style="max-width: 400px; margin: 0 auto;">
        <label>Topic</label><input id="mockTopic" placeholder="e.g. Algebra" />
        <label>Or pick from Study Planner</label>
        <select id="mockTopicPicker">
          <option value="">Select planner topic (optional)</option>
          ${topicOptions}
        </select>
        <label>Questions</label><input id="mockQuestions" type="number" min="1" max="12" value="5" />
        <button class="primary" id="generateMockBtn" style="margin-top:16px; width: 100%;">Generate Mock Test</button>
        ${state.mockTest ? `<div class="panel" style="margin-top:24px; background: var(--muted);"><pre style="white-space:pre-wrap; margin:0; font-size: 12px;">${escapeHtml(cleanDisplayText(state.mockTest))}</pre></div>` : ''}
      </div>
    </div>`;
}

function settingsView() {
  return `
    <div class="content-area">
      <div class="header"><h2>Settings</h2></div>
      <div class="panel" style="max-width: 400px; margin: 0 auto;">
        <label>Display Name</label><input id="profileName" value="${escapeHtml(state.user?.name || "")}" />
        <label>Email</label><input id="profileEmail" type="email" value="${escapeHtml(state.user?.email || "")}" />
        <button class="primary" id="saveProfileBtn" style="margin-top:16px;">Save Changes</button>
        <p id="settingsMsg" class="small muted" style="margin-top: 16px;"></p>
      </div>
    </div>`;
}

function journalView() {
  const entries = state.journalEntries.map(entry => `
    <div class="panel" style="margin-bottom: 12px;">
      <div class="small muted" style="margin-bottom: 8px;">${escapeHtml(entry.date)}</div>
      <div style="font-size: 13px; line-height: 1.5; white-space: pre-wrap;">${escapeHtml(entry.text)}</div>
      <div style="margin-top: 12px; display: flex; justify-content: flex-end;">
         <button class="danger icon-btn delete-journal-btn" data-entry="${entry.id}" style="padding: 4px 8px; font-size:11px;">Delete</button>
      </div>
    </div>
  `).join("");

  return `
    <div class="content-area">
      <div class="header">
        <h2>Study Journal</h2>
      </div>
      <div style="max-width: 600px; margin: 0 auto; width: 100%;">
        <div class="panel" style="margin-bottom: 24px;">
          <label>New Entry</label>
          <textarea id="newJournalText" placeholder="What did you study today? How did it go?" style="min-height: 80px;"></textarea>
          <div style="display: flex; justify-content: flex-end; margin-top: 12px;">
            <button class="primary" id="addJournalBtn">Save Entry</button>
          </div>
        </div>
        <div class="list">
          ${entries || `<p class="muted">No journal entries yet. Start writing!</p>`}
        </div>
      </div>
    </div>`;
}

function placeholder(title, icon) {
  return `
    <div class="content-area" style="display: flex; align-items: center; justify-content: center;">
      <div class="panel" style="text-align: center;">
        <h2 class="card-title" style="font-size: 20px; margin-bottom: 8px;">${icon} ${title}</h2>
        <p class="muted">This feature is coming soon!</p>
      </div>
    </div>`;
}

function dashboardView() {
  const now = new Date();
  const currentTopics = [];
  const upcomingTopics = [];
  let totalTopics = 0;
  
  state.studyPlans.forEach(plan => {
    plan.topics.forEach(t => {
      totalTopics++;
      if (t.startDate && t.endDate) {
        const start = new Date(t.startDate);
        const end = new Date(t.endDate);
        if (now >= start && now <= end) {
          currentTopics.push({ ...t, subject: plan.subject });
        }
        
        const diffDays = Math.ceil((end - now) / (1000 * 60 * 60 * 24));
        if (diffDays >= 0 && diffDays <= 7) {
          upcomingTopics.push({ ...t, subject: plan.subject, daysLeft: diffDays });
        }
      }
    });
  });
  
  const score = (totalTopics * 10) + (state.journalEntries.length * 5) + 50; 
  
  const currentHtml = currentTopics.length 
    ? currentTopics.map(t => `<div style="margin-bottom:8px; font-size:13px;">• <strong>${escapeHtml(t.subject)}</strong>: ${escapeHtml(t.title)}</div>`).join("")
    : `<p class="muted small">No active topics for today.</p>`;
    
  const upcomingHtml = upcomingTopics.length
    ? upcomingTopics.map(t => `<div style="margin-bottom:8px; font-size:13px;">• <strong>${escapeHtml(t.subject)}</strong>: ${escapeHtml(t.title)} <span class="muted">(${t.daysLeft} days left)</span></div>`).join("")
    : `<p class="muted small">No upcoming deadlines this week.</p>`;

  return `
    <div class="content-area">
      <div class="header">
        <h2>Dashboard</h2>
      </div>
      <div style="max-width: 800px; margin: 0 auto; width: 100%;">
        
        <div class="row" style="margin-bottom: 24px; gap: 16px;">
          <div class="panel" style="flex: 1; text-align: center;">
            <h3 class="muted small" style="margin-top:0; text-transform:uppercase;">Learning Score</h3>
            <div style="font-size: 36px; font-weight: 700; color: var(--primary); margin: 12px 0;">${score}</div>
            <div class="small muted">Based on planner & journal activity</div>
          </div>
          
          <div class="panel" style="flex: 1;">
            <h3 class="card-title" style="margin-top:0; font-size: 15px;">Quick Actions</h3>
            <div style="display: flex; flex-direction: column; gap: 8px; margin-top: 12px;">
              <button class="secondary" style="width: 100%; text-align: left;" onclick="location.hash='#/chat'">💬 AI Study Helper</button>
              <button class="secondary" style="width: 100%; text-align: left;" onclick="location.hash='#/planner'">📅 Study Planner</button>
              <button class="secondary" style="width: 100%; text-align: left;" onclick="location.hash='#/mockTest'">📄 Take a Mock Test</button>
            </div>
          </div>
        </div>

        <div class="row" style="gap: 16px;">
          <div class="panel" style="flex: 1;">
            <h3 class="card-title" style="margin-top:0; font-size: 15px; border-bottom: 1px solid var(--border); padding-bottom: 8px;">Currently Studying</h3>
            <div style="margin-top: 12px;">${currentHtml}</div>
          </div>
          
          <div class="panel" style="flex: 1;">
            <h3 class="card-title" style="margin-top:0; font-size: 15px; border-bottom: 1px solid var(--border); padding-bottom: 8px;">Upcoming Deadlines</h3>
            <div style="margin-top: 12px;">${upcomingHtml}</div>
          </div>
        </div>
        
      </div>
    </div>
  `;
}

function currentView() {
  if (!state.user) return authView();
  if (state.route === "home" || state.route === "") return dashboardView();
  if (state.route === "chat") return chatView();
  if (state.route === "calendar") return calendarView();
  if (state.route === "mockTest") return mockTestView();
  if (state.route === "planner") return plannerView();
  if (state.route === "journal") return journalView();
  if (state.route === "settings") return settingsView();
  return chatView();
}

function render() {
  document.getElementById("app").innerHTML = state.user ? shell(currentView()) : currentView();
  bindEvents();
  
  const msgBox = document.getElementById("messagesBox");
  if (msgBox) msgBox.scrollTop = msgBox.scrollHeight;
}

async function loadConversations() {
  state.conversations = await api("/api/openai/conversations");
  if (!state.currentConversationId && state.conversations.length) {
    state.currentConversationId = state.conversations[state.conversations.length - 1].id;
  }
}

async function loadMessages() {
  if (!state.currentConversationId) {
    state.messages = [];
    return;
  }
  state.messages = await api(`/api/openai/conversations/${state.currentConversationId}/messages`);
}

async function bootstrapAuthed() {
  await loadConversations();
  await loadMessages();
  try {
    state.studyPlans = await api("/api/study/planner/subjects");
  } catch (_) {
    state.studyPlans = [];
  }
  try {
    state.journalEntries = await api("/api/study/journal/entries");
  } catch (_) {
    state.journalEntries = [];
  }
}

async function sendMessage() {
  const input = document.getElementById("messageInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";

  if (!state.currentConversationId) {
    try {
      const created = await api("/api/openai/conversations", {
        method: "POST",
        body: JSON.stringify({ title: "New Chat" }),
      });
      state.currentConversationId = created.id;
      await loadConversations();
    } catch (e) {
      alert(`Unable to create conversation: ${e.message}`);
      return;
    }
  }
  
  // Optimistic update
  state.messages.push({ role: "user", content: text });
  render();

  try {
    const res = await fetch(`/api/openai/conversations/${state.currentConversationId}/messages`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...authHeaders(),
      },
      body: JSON.stringify({ content: text }),
    });
    if (!res.ok) throw new Error("Backend offline");
    await loadMessages();
  } catch (e) {
    // Mock response if backend is offline
    setTimeout(() => {
      state.messages.push({ role: "assistant", content: "I'm a mock AI study assistant! Your backend seems offline, but you can continue testing the interface." });
      
      // Update conversation title if it's the first message
      const conv = state.conversations.find(c => c.id === state.currentConversationId);
      if (conv && conv.title === "New Chat") {
        conv.title = text.slice(0, 20) + (text.length > 20 ? "..." : "");
      }
      render();
    }, 600);
  }
  render();
}

function bindEvents() {
  const themeBtn = document.getElementById("themeToggleBtn");
  if (themeBtn) {
    themeBtn.onclick = () => {
      state.theme = state.theme === "dark" ? "light" : "dark";
      localStorage.setItem("novamind_theme", state.theme);
      document.body.classList.toggle("dark-mode", state.theme === "dark");
      render();
    };
  }

  document.querySelectorAll("[data-nav]").forEach((el) => {
    el.onclick = () => {
      state.route = el.dataset.nav;
      location.hash = `#/${state.route}`;
      init().catch(alert);
    };
  });

  const loginBtn = document.getElementById("loginBtn");
  if (loginBtn) {
    loginBtn.onclick = async () => {
      const email = document.getElementById("authEmail").value.trim();
      const password = document.getElementById("authPassword").value;
      try {
        const out = await api("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
        setToken(out.token);
        state.user = out.user;
        await init();
      } catch (e) {
        document.getElementById("authMsg").textContent = e.message;
      }
    };
  }

  const registerBtn = document.getElementById("registerBtn");
  if (registerBtn) {
    registerBtn.onclick = async () => {
      const name = document.getElementById("regName").value.trim();
      const email = document.getElementById("authEmail").value.trim();
      const password = document.getElementById("authPassword").value;
      try {
        const out = await api("/api/auth/register", { method: "POST", body: JSON.stringify({ name, email, password }) });
        setToken(out.token);
        state.user = out.user;
        await init();
      } catch (e) {
        document.getElementById("authMsg").textContent = e.message;
      }
    };
  }

  const logoutBtn = document.getElementById("logoutBtn");
  if (logoutBtn) {
    logoutBtn.onclick = async () => {
      try { await api("/api/auth/logout", { method: "POST" }); } catch (_) {}
      setToken("");
      state.user = null;
      state.currentConversationId = null;
      state.messages = [];
      state.conversations = [];
      render();
    };
  }

  const newConvBtn = document.getElementById("newConvBtn");
  if (newConvBtn) {
    newConvBtn.onclick = async () => {
      try {
        const out = await api("/api/openai/conversations", { method: "POST", body: JSON.stringify({ title: "New Chat" }) });
        await loadConversations();
        state.currentConversationId = out.id;
        await loadMessages();
        render();
      } catch (e) {
        // Fallback for mock frontend
        const id = Date.now();
        state.conversations.unshift({ id, title: "New Chat" });
        state.currentConversationId = id;
        state.messages = [];
        render();
      }
    };
  }

  document.querySelectorAll("[data-conv]").forEach((el) => {
    el.onclick = async () => {
      state.currentConversationId = Number(el.dataset.conv);
      await loadMessages();
      render();
    };
  });

  document.querySelectorAll("[data-conv-rename]").forEach((el) => {
    el.onclick = async () => {
      const convId = Number(el.dataset.convRename);
      const current = state.conversations.find((c) => c.id === convId);
      if (!current) return;
      const nextTitle = prompt("Rename conversation:", current.title);
      if (!nextTitle) return;
      const cleaned = nextTitle.trim();
      if (cleaned.length < 2) {
        alert("Title must be at least 2 characters.");
        return;
      }
      await api(`/api/openai/conversations/${convId}`, {
        method: "PATCH",
        body: JSON.stringify({ title: cleaned }),
      });
      const target = state.conversations.find((c) => c.id === convId);
      if (target) target.title = cleaned;
      render();
    };
  });

  const sendBtn = document.getElementById("sendBtn");
  if (sendBtn) sendBtn.onclick = () => sendMessage().catch(alert);

  const messageInput = document.getElementById("messageInput");
  if (messageInput) {
    messageInput.onkeydown = (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        sendMessage().catch(alert);
      }
    };
  }

  const micBtn = document.getElementById("micBtn");
  if (micBtn) {
    micBtn.onclick = () => {
      const input = document.getElementById("messageInput");
      if ("webkitSpeechRecognition" in window) {
        const recognition = new webkitSpeechRecognition();
        recognition.onresult = (event) => {
          input.value += event.results[0][0].transcript;
        };
        recognition.start();
      } else {
        alert("Speech recognition is not supported in this browser.");
      }
    };
  }

  const deleteConvBtn = document.getElementById("deleteConvBtn");
  if (deleteConvBtn) {
    deleteConvBtn.onclick = async () => {
      if (!state.currentConversationId) return;
      await api(`/api/openai/conversations/${state.currentConversationId}`, { method: "DELETE" });
      state.currentConversationId = null;
      await loadConversations();
      await loadMessages();
      render();
    };
  }



  const generateMockBtn = document.getElementById("generateMockBtn");
  if (generateMockBtn) {
    generateMockBtn.onclick = async () => {
      const topicInput = document.getElementById("mockTopic").value.trim();
      const pickedTopic = (document.getElementById("mockTopicPicker")?.value || "").trim();
      const topic = topicInput || pickedTopic;
      const questions = Number(document.getElementById("mockQuestions").value || "5");
      const out = await api("/api/study/mock-test", {
        method: "POST",
        body: JSON.stringify({ topic, questions, conversationId: state.currentConversationId || null }),
      });
      state.mockTest = out.test;
      render();
    };
  }

  const saveProfileBtn = document.getElementById("saveProfileBtn");
  if (saveProfileBtn) {
    saveProfileBtn.onclick = async () => {
      const name = document.getElementById("profileName").value.trim();
      const email = document.getElementById("profileEmail").value.trim();
      try {
        const out = await api("/api/auth/profile", { method: "POST", body: JSON.stringify({ name, email }) });
        state.user = out.user;
        document.getElementById("settingsMsg").textContent = "Profile updated successfully!";
        document.getElementById("settingsMsg").style.color = "inherit";
      } catch (e) {
        document.getElementById("settingsMsg").textContent = e.message;
        document.getElementById("settingsMsg").style.color = "var(--danger)";
      }
    };
  }

  const addSubjectBtn = document.getElementById("addSubjectBtn");
  if (addSubjectBtn) {
    addSubjectBtn.onclick = async () => {
      const title = document.getElementById("newSubjectTitle").value.trim();
      if (title) {
        const created = await api("/api/study/planner/subjects", {
          method: "POST",
          body: JSON.stringify({ subject: title }),
        });
        state.studyPlans.unshift(created);
        render();
      }
    };
  }

  document.querySelectorAll(".add-topic-btn").forEach(btn => {
    btn.onclick = async () => {
      const planId = Number(btn.dataset.subject);
      const plan = state.studyPlans.find(p => p.id === planId);
      if (!plan) return;
      
      const title = document.getElementById(`topicName_${planId}`).value.trim();
      const linksStr = document.getElementById(`topicLinks_${planId}`).value;
      const links = linksStr ? linksStr.split(',').map(l => l.trim()).filter(l => l) : [];
      const startDate = document.getElementById(`topicStart_${planId}`).value;
      const endDate = document.getElementById(`topicEnd_${planId}`).value;
      const pdfInput = document.getElementById(`topicPdfFile_${planId}`);
      
      let localPdf = null;
      if (pdfInput && pdfInput.files && pdfInput.files[0]) {
        const file = pdfInput.files[0];
        const formData = new FormData();
        formData.append("file", file);
        const uploadRes = await fetch("/api/study/planner/upload-pdf", {
          method: "POST",
          headers: { ...authHeaders() },
          body: formData,
        });
        if (!uploadRes.ok) {
          let message = `Upload failed (${uploadRes.status})`;
          try {
            const data = await uploadRes.json();
            if (data.detail) message = data.detail;
          } catch (_) {}
          throw new Error(message);
        }
        const uploaded = await uploadRes.json();
        localPdf = { name: uploaded.fileName, url: uploaded.fileUrl };
      }
      
      if (title) {
        const createdTopic = await api(`/api/study/planner/subjects/${planId}/topics`, {
          method: "POST",
          body: JSON.stringify({
            title,
            links,
            localPdfName: localPdf ? localPdf.name : null,
            localPdfUrl: localPdf ? localPdf.url : null,
            startDate,
            endDate,
          }),
        });
        plan.topics.unshift(createdTopic);
        render();
      }
    };
  });

  document.querySelectorAll(".delete-subject-btn").forEach((btn) => {
    btn.onclick = async () => {
      const subjectId = Number(btn.dataset.subject);
      await api(`/api/study/planner/subjects/${subjectId}`, { method: "DELETE" });
      state.studyPlans = state.studyPlans.filter((p) => p.id !== subjectId);
      render();
    };
  });

  document.querySelectorAll(".delete-topic-btn").forEach((btn) => {
    btn.onclick = async () => {
      const topicId = Number(btn.dataset.topic);
      await api(`/api/study/planner/topics/${topicId}`, { method: "DELETE" });
      state.studyPlans.forEach((p) => {
        p.topics = (p.topics || []).filter((t) => t.id !== topicId);
      });
      render();
    };
  });

  const addJournalBtn = document.getElementById("addJournalBtn");
  if (addJournalBtn) {
    addJournalBtn.onclick = async () => {
      const text = document.getElementById("newJournalText").value.trim();
      if (text) {
        const created = await api("/api/study/journal/entries", {
          method: "POST",
          body: JSON.stringify({ text }),
        });
        state.journalEntries.unshift(created);
        render();
      }
    };
  }

  document.querySelectorAll(".delete-journal-btn").forEach((btn) => {
    btn.onclick = async () => {
      const entryId = Number(btn.dataset.entry);
      await api(`/api/study/journal/entries/${entryId}`, { method: "DELETE" });
      state.journalEntries = state.journalEntries.filter((e) => e.id !== entryId);
      render();
    };
  });
}

async function init() {
  document.body.classList.toggle("dark-mode", state.theme === "dark");
  state.route = (location.hash || "#/home").slice(2);
  if (state.token) {
    try {
      const me = await api("/api/auth/me");
      state.user = me.user;
      await bootstrapAuthed();
    } catch (_) {
      setToken("");
      state.user = null;
    }
  }
  render();
}

window.addEventListener("hashchange", () => init().catch(alert));
init().catch((e) => {
  document.getElementById("app").innerHTML = `<pre style="padding:20px;">${escapeHtml(String(e.message || e))}</pre>`;
});
