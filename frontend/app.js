const $ = (id) => document.getElementById(id);
const el = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};

const EXAMPLES = [
  "Which product generated the most revenue this quarter?",
  "Monthly revenue for the last 12 months",
  "Revenue by region this year",
  "Top 5 customers by total spend",
];
let last = null;   // last successful answer
let chart = null;
let money = true;  // the sample data is in rupees; uploaded files have no known currency
let pending = null;  // file waiting for "Save and use"

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data && typeof data.detail === "string" ? data.detail : "Something went wrong.";
    throw new Error(detail);
  }
  return data;
}

function setStatus(message, isError = false) {
  $("status").textContent = message;
  $("status").className = isError ? "error" : "muted";
}

// Built with text nodes only, so model output is never parsed as HTML.
function highlight(sql) {
  const pattern = /('(?:[^']|'')*')|\b(SELECT|FROM|WHERE|GROUP BY|ORDER BY|LIMIT|JOIN|LEFT|RIGHT|INNER|ON|USING|AS|AND|OR|NOT|IN|BETWEEN|DESC|ASC|WITH|HAVING|UNION|CASE|WHEN|THEN|ELSE|END|SUM|COUNT|AVG|MIN|MAX|ROUND|DATE_TRUNC|CURRENT_DATE|INTERVAL)\b|(\b\d+(?:\.\d+)?\b)/gi;
  const nodes = [];
  let end = 0;
  for (const match of sql.matchAll(pattern)) {
    nodes.push(document.createTextNode(sql.slice(end, match.index)));
    nodes.push(el("span", match[0], match[1] ? "str" : match[2] ? "kw" : "num"));
    end = match.index + match[0].length;
  }
  nodes.push(document.createTextNode(sql.slice(end)));
  $("sql").replaceChildren(...nodes);
}

const isNumber = (v) => v !== null && v !== "" && !isNaN(Number(v));
const isPercent = (column) => /percent|pct/i.test(column);
const isMoney = (column) =>
  money && /revenue|price|amount|spend|order_value/i.test(column) && !/percent|pct|share|ratio|growth|count/i.test(column);
// Decimals may arrive as strings; format them, but leave ids, years and text alone.
function format(value, column) {
  if (value === null) return "—";
  if (!isNumber(value) || /(^|_)(id|year)$/i.test(column)) return String(value);
  const number = Number(value).toLocaleString("en-IN", { maximumFractionDigits: 2 });
  return (isMoney(column) ? "₹" : "") + number + (isPercent(column) ? "%" : "");
}

// Short axis labels in the Indian system: 12L = 12 lakh, 1.5Cr = 1.5 crore.
function compact(value, column) {
  const size = Math.abs(value);
  const [divisor, unit] = size >= 1e7 ? [1e7, "Cr"] : size >= 1e5 ? [1e5, "L"] : size >= 1e3 ? [1e3, "K"] : [1, ""];
  return (isMoney(column) ? "₹" : "") + +(value / divisor).toFixed(1) + unit;
}

function renderStats(data) {
  const { columns, rows, chart: hint } = data;
  const tiles = [];
  if (hint && rows.length > 1) {
    const x = columns.indexOf(hint.x);
    const y = columns.indexOf(hint.y);
    const name = hint.x.replace(/_name$/, "").replaceAll("_", " ");
    const measure = hint.y.replaceAll("_", " ");
    const values = rows.map((r) => Number(r[y]));
    if (hint.type === "line") {
      const high = values.indexOf(Math.max(...values));
      const low = values.indexOf(Math.min(...values));
      tiles.push([`Highest ${measure}`, format(rows[high][y], hint.y), String(rows[high][x])],
                 [`Lowest ${measure}`, format(rows[low][y], hint.y), String(rows[low][x])]);
    } else if (values.every((v, i) => !i || v <= values[i - 1])) {   // only a true ranking has a leader
      tiles.push([`Top ${name}`, String(rows[0][x])], [measure, format(rows[0][y], hint.y)]);
      if (values[1] > 0) {
        const lead = (values[0] / values[1] - 1) * 100;
        tiles.push(["Lead over #2", `+${lead.toFixed(lead < 10 ? 1 : 0)}%`, String(rows[1][x])]);
      }
    }
  }
  $("stats").hidden = !tiles.length;
  $("stats").replaceChildren(...tiles.map(([label, value, note]) => {
    const tile = el("div", undefined, "stat");
    tile.append(el("span", label), el("strong", value));
    if (note) tile.append(el("small", note));
    return tile;
  }));
}

// A one-cell answer reads better as a large figure than as a table.
function renderHero(data) {
  const single = data.rows.length === 1 && data.columns.length === 1;
  $("hero").hidden = !single;
  document.querySelector(".split").hidden = single;
  if (!single) return;
  $("hero").querySelector("span").textContent = data.columns[0].replaceAll("_", " ");
  $("hero").querySelector("strong").textContent = format(data.rows[0][0], data.columns[0]);
}

function renderTable(data) {
  const { columns, rows, chart: hint } = data;
  // Number the rows only when they really are a ranking: a bar chart sorted high to low.
  const y = hint ? columns.indexOf(hint.y) : -1;
  const ranked = hint?.type === "bar" && rows.every((r, i) => !i || Number(r[y]) <= Number(rows[i - 1][y]));
  const numeric = columns.map((_, i) => rows.every((r) => r[i] === null || isNumber(r[i])));

  const head = el("tr");
  if (ranked) head.append(el("th", "Rank"));
  columns.forEach((c, i) => head.append(el("th", c.replaceAll("_", " "), numeric[i] ? "num-cell" : "")));
  const body = rows.map((row, index) => {
    const tr = el("tr");
    if (ranked) tr.append(el("td", String(index + 1)));
    row.forEach((v, i) => tr.append(el("td", format(v, columns[i]), numeric[i] ? "num-cell" : "")));
    return tr;
  });
  $("table").replaceChildren(head, ...body);
}

function renderChart(data) {
  chart?.destroy();
  chart = null;
  const hint = data.chart;
  $("chart-box").hidden = !hint || !window.Chart;
  if ($("chart-box").hidden) return;
  const x = data.columns.indexOf(hint.x);
  const y = data.columns.indexOf(hint.y);
  const line = hint.type === "line";
  const labels = data.rows.map((r) => String(r[x]));
  // Long or numerous category names are easier to read on horizontal bars.
  const sideways = !line && (labels.length > 8 || labels.some((l) => l.length > 14));
  $("chart-box").style.height = sideways ? `${Math.max(300, labels.length * 28 + 60)}px` : "";
  const css = getComputedStyle(document.documentElement);
  const token = (name) => css.getPropertyValue(name).trim();
  const series = token("--series"), grid = token("--line"), ink = token("--muted");
  const categoryAxis = { grid: { display: false }, ticks: { color: ink } };
  const valueAxis = { beginAtZero: true, border: { display: false }, grid: { color: grid },
                      ticks: { color: ink, callback: (value) => compact(value, hint.y) } };
  chart = new Chart($("chart"), {
    type: hint.type,
    data: {
      labels,
      datasets: [{
        label: hint.y.replaceAll("_", " "), data: data.rows.map((r) => Number(r[y])),
        backgroundColor: line ? series + "22" : series, borderColor: series, pointBackgroundColor: series,
        borderWidth: line ? 2 : 0, borderRadius: 4, maxBarThickness: 40, fill: line, cubicInterpolationMode: "monotone", pointRadius: 4,
      }],
    },
    options: {
      maintainAspectRatio: false,
      indexAxis: sideways ? "y" : "x",
      interaction: line ? { mode: "index", intersect: false } : {},
      plugins: {
        legend: { display: false },
        title: { display: true, text: hint.y.replaceAll("_", " "), color: ink },
        tooltip: { callbacks: { label: (item) => format(item.raw, hint.y) } },
      },
      scales: sideways ? { x: valueAxis, y: categoryAxis } : { x: categoryAxis, y: valueAxis },
    },
  });
}

function render(data) {
  money = data.dataset === "sample";
  highlight(data.sql);
  $("explanation").textContent = data.explanation;
  $("meta").textContent = `${data.row_count} ${data.row_count === 1 ? "row" : "rows"} returned • ${data.exec_time}s`;
  $("result").hidden = false;
  renderStats(data);
  renderHero(data);
  renderTable(data);
  renderChart(data);
  $("pipeline").classList.add("compact");
  $("insight").textContent = data.insight;
  $("ring").hidden = !data.share;
  if (data.share) {
    $("ring").style.setProperty("--p", data.share.percent);
    $("ring").title = `${data.share.label}: share of total`;
    $("percent").textContent = `${Math.round(data.share.percent)}%`;
  }
}

function setBusy(busy) {
  $("send").disabled = busy;
  $("loading").hidden = !busy;
  $("pipeline").classList.toggle("busy", busy);
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  const body = { question, dataset: $("dataset").value };
  if ($("send").disabled) return;   // a request is already running
  if ($("followup").checked && last?.dataset === body.dataset) body.previous = { question: last.question, sql: last.sql };
  setBusy(true);
  $("result").hidden = true;
  setStatus("Thinking…");
  try {
    last = await api("/api/ask", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    render(last);
    setStatus("");
    setBusy(false);
    $("result").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    setBusy(false);
  }
});

$("copy").addEventListener("click", async () => {
  await navigator.clipboard.writeText(last.sql);
  $("copy").textContent = "Copied";
  setTimeout(() => ($("copy").textContent = "Copy SQL"), 1500);
});

$("csv").addEventListener("click", () => {
  const cell = (v) => {
    let text = v === null ? "" : String(v);
    // Stop spreadsheets from running a value as a formula.
    if (/^[=+\-@]/.test(text) && !isNumber(text)) text = "'" + text;
    return `"${text.replaceAll('"', '""')}"`;
  };
  const csv = [last.columns, ...last.rows].map((r) => r.map(cell).join(",")).join("\r\n");
  const link = el("a");
  link.href = URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" }));
  link.download = "result.csv";
  link.click();
  URL.revokeObjectURL(link.href);
});

const loaders = {
  async schema(view) {
    const data = await api(`/api/schema?dataset=${encodeURIComponent($("dataset").value)}`);
    for (const [name, columns] of Object.entries(data.tables)) {
      const card = el("div", undefined, "card");
      card.append(el("h2", name));
      columns.forEach((c) => {
        const row = el("div", undefined, "column");
        row.append(el("b", c.name), el("span", c.type));
        card.append(row);
      });
      view.append(card);
    }
  },
  async history(view) {
    const items = await api("/api/history");
    if (!items.length) view.append(el("p", "No questions yet.", "muted"));
    for (const item of items) {
      const button = el("button", undefined, "card history-item");
      button.append(el("b", item.question),
        el("div", `${new Date(item.created_at).toLocaleString()} · ${item.row_count} rows`, "muted"),
        el("div", item.insight));
      button.addEventListener("click", () => {
        const known = [...$("dataset").options].some((o) => o.value === item.dataset);
        if (!known) {
          show("ask");
          setStatus("The file used for that question has been deleted.", true);
          return;
        }
        selectDataset(item.dataset);
        $("question").value = item.question;
        show("ask");
        $("form").requestSubmit();
      });
      view.append(button);
    }
  },
  async settings(view) {
    const s = await api("/api/settings");
    const card = el("div", undefined, "card");
    card.append(el("h2", "Settings"),
      el("p", `Model: ${s.model}`),
      el("p", `API key: ${s.llm_configured ? "configured" : "missing — set LLM_API_KEY in .env"}`),
      el("p", `Row limit: ${s.max_rows} · Query timeout: ${s.timeout_ms / 1000}s`),
      el("p", "Change these in .env and restart the server.", "muted"));
    view.append(card);
  },
};

async function show(name) {
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== name));
  document.querySelectorAll("nav button[data-view]").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
  if (!loaders[name]) return;
  const view = $(name);
  const content = document.createDocumentFragment();
  try {
    await loaders[name](content);
  } catch (error) {
    content.append(el("p", error.message, "muted"));
  }
  view.replaceChildren(content);
}

$("theme").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = localStorage.theme = next;
  if (last) renderChart(last);   // the chart reads its colours from CSS
});

document.querySelectorAll("nav button[data-view]").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
async function showExamples() {
  const dataset = $("dataset").value;
  let questions = EXAMPLES;
  if (dataset !== "sample") {
    questions = ["How many rows are there?", "Show the first 10 rows"];
    try {
      const columns = (await api(`/api/schema?dataset=${encodeURIComponent(dataset)}`)).tables[dataset];
      const label = columns.find((c) => c.type === "text");
      const measure = columns.find((c) => /int|numeric/.test(c.type) && !/(^|_)(id|year|no)$/.test(c.name));
      const words = (c) => c.name.replaceAll("_", " ");
      if (label && measure) questions.unshift(`Total ${words(measure)} by ${words(label)}`);
    } catch { /* the generic questions still work */ }
    if ($("dataset").value !== dataset) return;  // changed while loading
  }
  const chips = questions.map((text) => {
    const chip = el("button", text, "chip");
    chip.type = "button";
    chip.addEventListener("click", () => {
      $("question").value = text;
      $("form").requestSubmit();
    });
    return chip;
  });
  $("examples").replaceChildren(el("span", "Try:", "muted"), ...chips);
}

function selectDataset(name) {
  $("dataset").value = name;
  $("remove").hidden = name === "sample";
  $("question").value = "";
  $("question").placeholder = name === "sample"
    ? "Which product generated the most revenue this quarter?" : "Ask a question about your file";
  $("result").hidden = true;
  setStatus("");
  showExamples();
}

async function loadDatasets(selected = "sample") {
  let uploaded = [];
  try {
    uploaded = await api("/api/uploads");
  } catch (error) {
    setStatus(error.message, true);
  }
  const options = [new Option("Sample sales data", "sample"), ...uploaded.map((t) => new Option(t.file, t.name))];
  $("dataset").replaceChildren(...options);
  selectDataset(options.some((o) => o.value === selected) ? selected : "sample");
}

const sendFile = (path, file) => api(`${path}?filename=${encodeURIComponent(file.name)}`, {
  method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
});

function closePreview() {
  pending = null;
  $("preview").hidden = true;
  $("file").value = "";
}

$("upload").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", async () => {
  const file = $("file").files[0];
  if (!file) return;
  closePreview();
  setStatus("Reading file…");
  try {
    const data = await sendFile("/api/uploads/preview", file);
    const head = el("tr");
    data.columns.forEach((c, i) => {
      const th = el("th", c);
      th.append(el("small", data.types[i]));
      head.append(th);
    });
    const body = data.rows.map((row) => {
      const tr = el("tr");
      row.forEach((v) => tr.append(el("td", v === null ? "—" : String(v))));
      return tr;
    });
    $("preview-table").replaceChildren(head, ...body);
    $("preview-title").textContent = `${file.name}: ${data.row_count.toLocaleString("en-IN")} rows, ${data.columns.length} columns`;
    pending = file;
    $("preview").hidden = false;
    setStatus("");
  } catch (error) {
    $("file").value = "";
    setStatus(error.message, true);
  }
});

$("save").addEventListener("click", async () => {
  if (!pending) return;
  $("save").disabled = true;
  try {
    const saved = await sendFile("/api/uploads", pending);
    closePreview();
    await loadDatasets(saved.name);
    setStatus(`Saved ${saved.row_count.toLocaleString("en-IN")} rows. Ask a question about them.`);
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    $("save").disabled = false;
  }
});

$("cancel").addEventListener("click", closePreview);
$("dataset").addEventListener("change", () => selectDataset($("dataset").value));
$("remove").addEventListener("click", async () => {
  const option = $("dataset").selectedOptions[0];
  if (!confirm(`Delete the uploaded data "${option.text}"?`)) return;
  try {
    await api(`/api/uploads/${encodeURIComponent(option.value)}`, { method: "DELETE" });
    await loadDatasets();
  } catch (error) {
    setStatus(error.message, true);
  }
});

loadDatasets();
