"use strict";

const joints = {
  shoulder_pan: "Основание",
  shoulder_lift: "Плечо",
  elbow_flex: "Локоть",
  wrist_flex: "Сгиб запястья",
  wrist_roll: "Поворот запястья",
};
const armNames = { black: "Чёрная", white: "Белая" };
const directions = { "black-white": ["black", "white"], "white-black": ["white", "black"] };
const labels = { idle: "Ожидание", starting: "Подключение", running: "Сеанс идёт", stopping: "Остановка", error: "Ошибка сеанса" };
const activeStates = new Set(["starting", "running", "stopping"]);
const byId = (id) => document.getElementById(id);
const modeInputs = [...document.querySelectorAll('input[name="mode"]')];
const directionInputs = [...document.querySelectorAll('input[name="direction"]')];
const clientKey = "lerobot-panel-client";
const client = sessionStorage.getItem(clientKey) || crypto.randomUUID();
sessionStorage.setItem(clientKey, client);
const canvas = byId("chart");
const context = canvas.getContext("2d");
const jointButtons = {};
const number = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const degree = (value) => Number.isFinite(value) ? number.format(value) + "°" : "—";

let snapshot = {state: "idle", ports: {}};
let online = false;
let samples = [];
let cursor = 0;
let run = null;
let selectedJoint = "elbow_flex";
let pending = false;
let panelError = null;

function selection(group) {
  return group.find((input) => input.checked).value;
}

function chartSamples() {
  if (snapshot.mode === selection(modeInputs) && snapshot.direction === selection(directionInputs) && samples.length) {
    return samples;
  }
  return selection(modeInputs) === "demo" ? preview : [];
}

function demoPreview() {
  return Array.from({length: 121}, (_, index) => {
    const t = index / 10;
    const leader = {}, follower = {};
    Object.keys(joints).forEach((joint, axis) => {
      const amplitude = [24, 36, 51, 28, 32][axis];
      const rate = 0.96 + axis * 0.13;
      leader[joint] = amplitude * Math.sin(t * rate);
      follower[joint] = amplitude * 0.94 * Math.sin(Math.max(0, t - 0.19) * rate);
    });
    return {t, leader, follower};
  });
}
const preview = demoPreview();

for (const [joint, title] of Object.entries(joints)) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "joint";
  button.innerHTML = '<span class="joint-title"></span><span class="joint-values"><span>—</span><span>—</span></span>';
  button.firstElementChild.textContent = title;
  button.addEventListener("click", () => { selectedJoint = joint; render(); });
  jointButtons[joint] = button;
  byId("joints").append(button);
}

function render() {
  const active = activeStates.has(snapshot.state);
  if (active) {
    modeInputs.forEach((input) => { input.checked = input.value === snapshot.mode; });
    directionInputs.forEach((input) => { input.checked = input.value === snapshot.direction; });
  }
  const mode = selection(modeInputs);
  const direction = selection(directionInputs);
  const [leaderColor, followerColor] = directions[direction];
  const forwardOnlyElbow = mode === "hardware" && direction === "black-white";
  if (forwardOnlyElbow) selectedJoint = "elbow_flex";
  const feed = chartSamples();
  const last = feed.at(-1);
  const leaderAngle = last?.leader[selectedJoint];
  const followerAngle = last?.follower[selectedJoint];

  byId("server-status").classList.toggle("live", online && active);
  byId("server-status").classList.toggle("offline", !online);
  byId("server-status").lastElementChild.textContent = online ? labels[snapshot.state] : "Нет связи с панелью";
  byId("source-badge").textContent = mode === "hardware" ? "Манипуляторы" : feed === preview ? "Демо · пример" : "Демо";
  byId("source-badge").classList.toggle("hardware", mode === "hardware");
  byId("leader-metric-label").textContent = armNames[leaderColor] + " · ведущая";
  byId("follower-metric-label").textContent = armNames[followerColor] + " · ведомая";
  byId("leader-value").textContent = degree(leaderAngle);
  byId("follower-value").textContent = degree(followerAngle);
  byId("difference-value").textContent = degree(Math.abs(leaderAngle - followerAngle));
  byId("selected-joint").textContent = joints[selectedJoint];
  byId("chart-empty").hidden = Boolean(last);

  const allPorts = ["black", "white"].every((color) => snapshot.ports[color]);
  byId("profile").textContent = mode === "demo"
    ? "Симуляция пяти осей без включения моторов."
    : !allPorts
      ? "Для запуска нужен доступ к обоим USB-портам."
      : forwardOnlyElbow
        ? "Белая повторяет локоть. Остальные оси белой пока не отрабатывают команды."
        : "Чёрная повторяет пять осей. Захват выключен.";

  for (const [color] of Object.entries(armNames)) {
    const ready = online && snapshot.ports[color];
    byId("port-" + color).classList.toggle("live", Boolean(ready));
    byId("port-" + color + "-status").textContent = ready ? "USB доступен" : online ? "USB недоступен" : "Нет данных";
  }
  for (const [joint, button] of Object.entries(jointButtons)) {
    button.disabled = forwardOnlyElbow && joint !== "elbow_flex";
    button.setAttribute("aria-pressed", String(joint === selectedJoint));
    button.lastElementChild.firstElementChild.textContent = degree(last?.leader[joint]);
    button.lastElementChild.lastElementChild.textContent = degree(last?.follower[joint]);
  }
  for (const input of [...modeInputs, ...directionInputs]) input.disabled = active || pending;
  byId("start").disabled = !online || active || pending || (mode === "hardware" && !allPorts);
  byId("stop").disabled = !online || !active || snapshot.state === "stopping" || pending;
  byId("present-stop").hidden = !active;
  byId("present-stop").disabled = byId("stop").disabled;
  const feedback = panelError || snapshot.message;
  byId("feedback").textContent = feedback || "";
  byId("feedback").hidden = !feedback;
  byId("feedback").classList.toggle("error", Boolean(panelError || snapshot.state === "error"));
  drawChart(feed);
}

function drawChart(feed) {
  if (!context) return;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  const pixels = [Math.round(width * ratio), Math.round(height * ratio)];
  if (canvas.width !== pixels[0] || canvas.height !== pixels[1]) [canvas.width, canvas.height] = pixels;
  const c = context;
  c.setTransform(ratio, 0, 0, ratio, 0, 0);
  c.clearRect(0, 0, width, height);

  const padding = {left: 48, top: 14, right: 13, bottom: 28};
  const plotWidth = width - padding.left - padding.right;
  const plotHeight = height - padding.top - padding.bottom;
  const end = Math.max(12, feed.at(-1)?.t || 0), begin = end - 12;
  const visible = feed.filter((sample) => sample.t >= begin - 0.15);
  const maxAngle = Math.max(25, ...visible.flatMap((sample) => [
    Math.abs(sample.leader[selectedJoint] ?? 0), Math.abs(sample.follower[selectedJoint] ?? 0),
  ]));
  const bound = Math.ceil(maxAngle * 1.14 / 20) * 20;
  const x = (time) => padding.left + (time - begin) / 12 * plotWidth;
  const y = (value) => padding.top + (bound - value) / (bound * 2) * plotHeight;

  c.lineWidth = 1;
  c.font = "12px system-ui";
  c.fillStyle = "#9caec3";
  c.textBaseline = "middle";
  for (let index = 0; index < 5; index++) {
    const angle = bound - index * bound / 2, pos = y(angle);
    c.strokeStyle = index === 2 ? "#5a7183" : "#2a3747";
    c.setLineDash(index === 2 ? [4, 4] : []);
    c.beginPath();
    c.moveTo(padding.left, pos);
    c.lineTo(width - padding.right, pos);
    c.stroke();
    c.textAlign = "right";
    c.fillText(angle + "°", padding.left - 8, pos);
  }
  c.setLineDash([]);
  for (let index = 0; index <= 4; index++) {
    const time = begin + index * 3, pos = x(time);
    c.strokeStyle = "#263647";
    c.beginPath();
    c.moveTo(pos, padding.top);
    c.lineTo(pos, height - padding.bottom);
    c.stroke();
    c.textAlign = index === 4 ? "right" : "center";
    c.fillText(Math.round(time) + " с", pos, height - 13);
  }

  c.save();
  c.beginPath();
  c.rect(padding.left - 0.5, padding.top - 0.5, plotWidth + 1, plotHeight + 1);
  c.clip();
  const traces = [["leader", "#69e8d0"], ["follower", "#ffb76b"]];
  for (const [key, color] of traces) {
    const points = visible.filter((sample) => Number.isFinite(sample[key][selectedJoint]));
    if (!points.length) continue;
    c.strokeStyle = color;
    c.lineWidth = 2.2;
    c.lineJoin = "round";
    c.lineCap = "round";
    c.beginPath();
    points.forEach((point, index) => {
      const px = x(point.t), py = y(point[key][selectedJoint]);
      if (index === 0) c.moveTo(px, py); else c.lineTo(px, py);
    });
    c.stroke();
    const last = points.at(-1);
    c.fillStyle = color;
    c.beginPath();
    c.arc(x(last.t), y(last[key][selectedJoint]), 3.5, 0, Math.PI * 2);
    c.fill();
  }
  c.restore();
}

async function request(path, data) {
  const options = {headers: {"X-Robot-Client": client}, signal: AbortSignal.timeout(2500)};
  if (data !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "Сервер вернул ошибку.");
  return body;
}

let polling = false;
async function poll() {
  if (polling) return;
  polling = true;
  try {
    const update = await request("/api/status?after=" + cursor);
    if (run !== update.run || cursor > update.sequence) {
      samples = [];
      cursor = 0;
      run = update.run;
    }
    if (update.samples.length) {
      samples.push(...update.samples.filter((item) => item.id > cursor));
      samples = samples.slice(-250);
      cursor = samples.at(-1)?.id || 0;
    }
    snapshot = update;
    online = true;
  } catch {
    online = false;
  } finally {
    polling = false;
    render();
  }
}

async function send(path, payload) {
  pending = true;
  panelError = null;
  render();
  try {
    await request(path, payload);
  } catch (error) {
    panelError = error.message;
  } finally {
    await poll();
    pending = false;
    render();
  }
}

[...modeInputs, ...directionInputs].forEach((input) => input.addEventListener("change", () => {
  panelError = null;
  render();
}));
byId("start").addEventListener("click", () => {
  const mode = selection(modeInputs), direction = selection(directionInputs);
  if (mode === "hardware") {
    const followerColor = directions[direction][1];
    const name = followerColor === "black" ? "чёрной" : "белой";
    if (!window.confirm("Убери руки и предметы из зоны движения " + name + " руки. Запустить телеоперацию?")) return;
  }
  send("/api/start", {mode, direction});
});
for (const id of ["stop", "present-stop"]) byId(id).addEventListener("click", () => send("/api/stop", {}));

function setPresentation(on) {
  document.body.classList.toggle("presenting", on);
  byId("present").lastElementChild.textContent = on ? "Выйти из показа" : "На весь экран";
}
byId("present").addEventListener("click", async () => {
  const on = !document.body.classList.contains("presenting");
  setPresentation(on);
  try {
    if (on && document.documentElement.requestFullscreen) await document.documentElement.requestFullscreen();
    if (!on && document.fullscreenElement) await document.exitFullscreen();
  } catch {
    // The expanded layout also works without browser fullscreen permission.
  }
});
document.addEventListener("fullscreenchange", () => setPresentation(Boolean(document.fullscreenElement)));
new ResizeObserver(() => drawChart(chartSamples())).observe(byId("chart-area"));
render();
poll();
setInterval(poll, 200);
