const $ = (selector) => document.querySelector(selector);
const stream = $('#chat-stream');
const traceList = $('#trace-list');
const form = $('#composer');
const textarea = $('#message');
const sendButton = $('#send-button');
let activeSessionId = null;
let busy = false;

function showToast(message) {
  const node = $('#toast');
  node.textContent = message;
  node.classList.add('show');
  window.setTimeout(() => node.classList.remove('show'), 3200);
}

function setDot(id, state, label) {
  const dot = $(id);
  dot.classList.remove('good', 'bad');
  if (state === true) dot.classList.add('good');
  if (state === false) dot.classList.add('bad');
  const target = id.replace('dot-', 'status-');
  $(target).textContent = label;
}

async function refreshHealth() {
  try {
    const response = await fetch('/api/health');
    const health = await response.json();
    const gigachat = health.gigachat || {};
    const configured = Boolean(gigachat.configured);
    setDot('#dot-api', health.demo_mode ? null : configured, health.demo_mode ? 'демо-режим' : (configured ? 'настроен' : 'нет ключа'));
    if (health.demo_mode) $('#dot-api').style.background = '#d1a34b';
    setDot('#dot-mcp', health.mcp_ok, health.mcp_ok ? 'подключён' : 'недоступен');
    setDot('#dot-rag', (health.rag?.chunks || 0) > 0, `${health.rag?.documents || 0} док.`);
    $('#mode-label').textContent = health.demo_mode
      ? 'Офлайн-демонстрация'
      : (configured ? `GigaChat · ${health.model}` : 'Настройте GigaChat в .env');
    $('#gigachat-account-status').textContent = configured
      ? `GigaChat · ${health.model}`
      : 'GigaChat: добавьте Authorization Key в .env';
  } catch (error) {
    setDot('#dot-api', false, 'недоступен');
    setDot('#dot-mcp', false, 'недоступен');
    setDot('#dot-rag', false, 'недоступен');
    $('#mode-label').textContent = 'Сервер недоступен';
  }
}

function addMessage(role, text) {
  $('#welcome-card')?.remove();
  const node = document.createElement('div');
  node.className = `message ${role}`;
  const label = document.createElement('div');
  label.className = 'message-label';
  label.textContent = role === 'user' ? 'МАСТЕР СМЕНЫ' : 'ПОМОЩНИК ПРОМТЕХА';
  const body = document.createElement('div');
  body.textContent = text;
  node.append(label, body);
  stream.append(node);
  stream.scrollTop = stream.scrollHeight;
  return node;
}

function showTyping() {
  const node = document.createElement('div');
  node.className = 'typing';
  node.id = 'typing';
  node.innerHTML = '<span></span><span></span><span></span> Агент анализирует задачу и вызывает инструменты…';
  stream.append(node);
  stream.scrollTop = stream.scrollHeight;
}

function renderTrace(items) {
  traceList.innerHTML = '';
  if (!items?.length) {
    traceList.innerHTML = '<div class="empty-trace"><span>○</span> Нет вызовов инструментов; обращение обработано проверкой безопасности или завершено без инструментов.</div>';
    $('#step-counter').textContent = '0 ШАГОВ';
    $('#trace-subtitle').textContent = 'Инструменты и источники';
    return;
  }
  $('#step-counter').textContent = `${items.length} ШАГОВ`;
  $('#trace-subtitle').textContent = 'Последовательность действий и фактические результаты';
  const labels = {
    MCP: 'MCP · внешний учёт',
    RAG: 'RAG · поиск по корпусу',
    HUMAN_APPROVAL_GATE: 'Контроль · подготовка заявки',
    MCP_AFTER_HUMAN_APPROVAL: 'MCP · регистрация после согласия',
    SAFETY_GATE: 'Безопасность · запрос отклонён',
    ERROR: 'Ошибка выполнения',
  };
  items.forEach((item, index) => {
    const row = document.createElement('div');
    row.className = 'trace-event';
    const number = document.createElement('div');
    number.className = 'trace-number';
    number.textContent = String(index + 1).padStart(2, '0');
    const main = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'trace-title';
    title.textContent = item.tool || 'Шаг';
    const detail = document.createElement('div');
    detail.className = 'trace-detail';
    detail.textContent = labels[item.kind] || item.kind || 'Событие';
    main.append(title, detail);
    const kind = document.createElement('div');
    kind.className = 'trace-kind';
    kind.textContent = item.kind || 'STEP';
    const data = document.createElement('pre');
    data.className = 'trace-expand';
    data.hidden = true;
    data.textContent = JSON.stringify({arguments: item.arguments, result: item.result}, null, 2);
    row.append(number, main, kind, data);
    row.addEventListener('click', () => { data.hidden = !data.hidden; });
    row.style.cursor = 'pointer';
    traceList.append(row);
  });
}

function renderPackage(payload) {
  if (!payload.package_path) return;
  $('#package-empty').classList.add('hidden');
  $('#package-content').classList.remove('hidden');
  $('#package-path').textContent = payload.package_path;
  const entries = [
    ['shift_note.md', 'Сменный лист', 'MD'],
    ['trace.json', 'Трасса действий', 'JSON'],
    ['request.json', 'Исходное обращение', 'JSON'],
  ];
  if (payload.created_ticket) entries.unshift(['ticket.json', 'Зарегистрированная заявка', 'JSON']);
  else if (payload.pending_approval) entries.unshift(['ticket_proposal.json', 'Черновик заявки', 'JSON']);
  else entries.unshift(['ticket_refusal.json', 'Отказ / отсутствие записи', 'JSON']);
  const list = $('#file-list');
  list.innerHTML = '';
  for (const [filename, title, type] of entries) {
    const link = document.createElement('a');
    link.className = 'file-link';
    link.href = `/api/sessions/${payload.session_id}/files/${filename}`;
    link.target = '_blank';
    const icon = document.createElement('span'); icon.textContent = '▤';
    const label = document.createElement('span'); label.textContent = title;
    const ext = document.createElement('small'); ext.textContent = type;
    link.append(icon, label, ext);
    list.append(link);
  }
}

function renderApproval(payload) {
  const card = $('#approval-panel');
  if (!payload.pending_approval) {
    card.classList.add('hidden');
    return;
  }
  const proposal = payload.pending_approval;
  $('#approval-equipment').textContent = proposal.equipment_id;
  $('#approval-priority').textContent = proposal.priority;
  $('#approval-issue').textContent = proposal.issue_summary;
  card.classList.remove('hidden');
  $('#approve-button').disabled = false;
  $('#reject-button').disabled = false;
}

async function submitRequest(message) {
  if (busy) return;
  busy = true;
  sendButton.disabled = true;
  addMessage('user', message);
  showTyping();
  $('#approval-panel').classList.add('hidden');
  try {
    const response = await fetch('/api/chat', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message}),
    });
    const payload = await response.json();
    $('#typing')?.remove();
    if (!response.ok) throw new Error(payload.detail || 'Ошибка обработки запроса');
    activeSessionId = payload.session_id;
    addMessage('assistant', payload.answer || 'Обработка завершена.');
    renderTrace(payload.trace);
    renderPackage(payload);
    renderApproval(payload);
    await refreshHealth();
  } catch (error) {
    $('#typing')?.remove();
    addMessage('assistant', `Не удалось выполнить обращение: ${error.message}`);
    showToast(error.message);
  } finally {
    busy = false;
    sendButton.disabled = false;
    textarea.focus();
  }
}

async function sendApproval(approve) {
  if (!activeSessionId || busy) return;
  busy = true;
  $('#approve-button').disabled = true;
  $('#reject-button').disabled = true;
  try {
    const response = await fetch('/api/confirm', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({session_id: activeSessionId, approve}),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || 'Не удалось обработать решение');
    renderTrace(payload.trace);
    renderPackage(payload);
    renderApproval(payload);
    addMessage('assistant', approve
      ? (payload.created_ticket ? `Заявка зарегистрирована: ${payload.created_ticket.ticket_id}. Пакет результата обновлён.` : 'Заявку не удалось зарегистрировать. Проверьте трассу.')
      : 'Вы отклонили создание заявки. Запись в учёт не выполнялась. Пакет результата обновлён.');
    showToast(approve ? 'Подтверждение обработано' : 'Создание заявки отклонено');
  } catch (error) {
    showToast(error.message);
    $('#approve-button').disabled = false;
    $('#reject-button').disabled = false;
  } finally {
    busy = false;
  }
}

form.addEventListener('submit', (event) => {
  event.preventDefault();
  const text = textarea.value.trim();
  if (!text) return;
  textarea.value = '';
  submitRequest(text);
});

textarea.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

document.querySelectorAll('.example-chip').forEach(button => {
  button.addEventListener('click', () => {
    textarea.value = button.dataset.example;
    textarea.focus();
  });
});
$('#approve-button').addEventListener('click', () => sendApproval(true));
$('#reject-button').addEventListener('click', () => sendApproval(false));

function updateClock() {
  $('#clock').textContent = new Intl.DateTimeFormat('ru-RU', {hour:'2-digit', minute:'2-digit'}).format(new Date());
}
updateClock();
window.setInterval(updateClock, 30000);
refreshHealth();
