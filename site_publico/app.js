const DATA_URL = "../site_data/votos.jsonl";
// URL da API (config.js). Sem resposta dela em 600 ms, o site usa o modo estático.
const API_BASE = (window.JURIS_CONFIG?.API_BASE ?? "").replace(/\/$/, "");
const AUTOS_DIR = "Autos";
const AUTOS_MANIFEST_URL = `${AUTOS_DIR}/manifest.json`;

const state = {
  mode: "static",
  query: "",
  resultado: "todos",
  instancia: "todas",
  // Significado (IA) é o padrão; ver modoEfetivo para quando a busca cai em Expressão.
  searchMode: document.querySelector("#search-mode").value,
  modoEfetivo: "phrase",
  iaRecurso: "",
  month: "",
  year: "",
  ordem: "relevancia",
  offset: 0,
  limit: 50,
  total: 0,
  items: [],
  records: [],
  byId: new Map(),
  selected: null,
  previewMode: "file",
  loadingData: false,
  autosLocais: null,
  autosDrive: null,
  iaInfracao: null,
  iaTermos: 0,
  iaResultados: null,
};

// Busca por significado: só os mais próximos interessam; abaixo disso vira ruído.
const IA_MAX_RESULTADOS = 200;
const IA_SIMILARES = 5;

const els = {
  stats: document.querySelector("#stats"),
  form: document.querySelector("#search-form"),
  input: document.querySelector("#search-input"),
  resultado: document.querySelector("#result-filter"),
  instance: document.querySelector("#instance-filter"),
  searchMode: document.querySelector("#search-mode"),
  month: document.querySelector("#month-filter"),
  year: document.querySelector("#year-filter"),
  ordem: document.querySelector("#sort-order"),
  resultCount: document.querySelector("#result-count"),
  results: document.querySelector("#results"),
  paginationBar: document.querySelector("#pagination-bar"),
  pagePrev: document.querySelector("#page-prev"),
  pageNext: document.querySelector("#page-next"),
  pageInfo: document.querySelector("#page-info"),
  empty: document.querySelector("#empty-state"),
  detailPane: document.querySelector(".detail-pane"),
  detail: document.querySelector("#detail"),
  detailTitle: document.querySelector("#detail-title"),
  detailSubtitle: document.querySelector("#detail-subtitle"),
  detailInstance: document.querySelector("#detail-instance"),
  openFile: document.querySelector("#open-file"),
  autos: document.querySelector("#autos"),
  preview: document.querySelector("#preview"),
  previewLabel: document.querySelector("#preview-label"),
  showText: document.querySelector("#show-text"),
  showFile: document.querySelector("#show-file"),
  similares: document.querySelector("#similares"),
  iaHint: document.querySelector("#ia-hint"),
  numVotos: document.querySelector("#num-votos"),
  numAutos: document.querySelector("#num-autos"),
  detailResultado: document.querySelector("#detail-resultado"),
  detailMeta: document.querySelector("#detail-meta"),
  copyLink: document.querySelector("#copy-link"),
};

const ICONES = "assets/icones.svg";

function escapeHtml(value = "") {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function snippetHtml(value = "") {
  return escapeHtml(value)
    .replaceAll("&lt;mark&gt;", "<mark>")
    .replaceAll("&lt;/mark&gt;", "</mark>");
}

function normalize(value = "") {
  return String(value)
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();
}

function tokenize(query) {
  return normalize(query).match(/[\p{L}\p{N}]+/gu) || [];
}

// O nome do arquivo traz o nome do autuado; na tela o voto aparece só por processo,
// infração e resultado. nome_arquivo continua nos dados e na pontuação da busca.
const TITULO_INFRACAO_MAX = 70;
const RESULTADOS_NO_NOME = [
  // INDEFERIDO antes de DEFERIDO: um contém o outro.
  [/\bindeferid[oa]\b/, "Indeferido"],
  [/\bnao conhecid[oa]\b/, "Não conhecido"],
  [/\bdeferid[oa]\b/, "Deferido"],
];

// "DEIXAR DE CONSTRUIR..." -> "Deixar de construir...": mais fácil de ler que caixa-alta.
function emFrase(texto = "") {
  const frase = String(texto).replace(/\s+/g, " ").trim().toLocaleLowerCase("pt-BR");
  return frase.charAt(0).toLocaleUpperCase("pt-BR") + frase.slice(1);
}

function infracaoResumida(infracao = "") {
  const texto = String(infracao).replace(/\s+/g, " ").trim().toLocaleLowerCase("pt-BR");
  if (!texto) return "";
  let resumo = texto;
  if (texto.length > TITULO_INFRACAO_MAX) {
    const corte = texto.slice(0, TITULO_INFRACAO_MAX);
    const espaco = corte.lastIndexOf(" ");
    resumo = `${(espaco > 40 ? corte.slice(0, espaco) : corte).replace(/[\s,.;:–-]+$/, "")}…`;
  }
  return resumo.charAt(0).toLocaleUpperCase("pt-BR") + resumo.slice(1);
}

function resultadoDoNome(nomeArquivo = "") {
  const nome = normalize(nomeArquivo);
  return RESULTADOS_NO_NOME.find(([padrao]) => padrao.test(nome))?.[1] || "";
}

function tituloPublico(record) {
  return [
    `Processo ${record.protocolo || "s/ nº"}`,
    infracaoResumida(record.autos?.[0]?.infracao),
    resultadoDoNome(record.nome_arquivo),
  ]
    .filter(Boolean)
    .join(" · ");
}

// ---------- Apresentação ----------

function icone(nome, classe = "icon") {
  return `<svg class="${classe}" aria-hidden="true"><use href="${ICONES}#${nome}"/></svg>`;
}

// Etiqueta do resultado: o do nome do arquivo (o mesmo do título) ou o que a IA leu do
// "Dispositivo da decisão" no treino (API: campo resultado; estático: resultados.bin).
const ETIQUETAS = {
  indeferido: ["Indeferido", "tag-indeferido"],
  deferido: ["Deferido", "tag-deferido"],
  "parcialmente deferido": ["Parcialmente deferido", "tag-parcial"],
  "não conhecido": ["Não conhecido", ""],
  extinto: ["Extinto", ""],
  diligência: ["Diligência", "tag-diligencia"],
};

function resultadoDe(record) {
  const doNome = resultadoDoNome(record.nome_arquivo);
  if (doNome) return doNome.toLocaleLowerCase("pt-BR");
  return record.resultado || state.iaResultados?.get(record.file_id) || "";
}

// Filtro "Resultado": Deferido inclui o parcialmente deferido; Não conhecido, o extinto.
// Usa o mesmo resultado da etiqueta; na API, a coluna grupo_resultado segue a mesma regra
// (api/services/resultados.py).
const GRUPO_DO_RESULTADO = {
  deferido: "deferido",
  "parcialmente deferido": "deferido",
  indeferido: "indeferido",
  "não conhecido": "nao_conhecido",
  extinto: "nao_conhecido",
  diligência: "diligencia",
};

function resultadoConfere(record) {
  return state.resultado === "todos" || GRUPO_DO_RESULTADO[resultadoDe(record)] === state.resultado;
}

// No modo estático o resultado lido pela IA vem de resultados.bin; o filtro precisa dele antes
// de filtrar (sem o arquivo, vale só o resultado do nome).
async function garantirResultadosIA() {
  if (state.resultado === "todos" || state.iaResultados) return;
  try {
    state.iaResultados = await IA.resultados();
  } catch {
    // Segue com o resultado do nome do arquivo.
  }
}

function etiquetaHtml(record) {
  const etiqueta = ETIQUETAS[resultadoDe(record)];
  return etiqueta ? `<span class="tag ${etiqueta[1]}">${etiqueta[0]}</span>` : "";
}

// Data da decisão: a última data por extenso do texto (a da assinatura).
const DATA_POR_EXTENSO = /\b(\d{1,2})º?\s+de\s+(janeiro|fevereiro|março|marco|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\s+de\s+(20\d{2})\b/gi;
const MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"];

function dataDe(record) {
  if (record.data) {
    const [ano, mes, dia] = record.data.split("-");
    return `${dia}/${mes}/${ano}`;
  }
  if (record._data !== undefined) return record._data;
  let ultima = null;
  for (const achado of (record.texto || "").matchAll(DATA_POR_EXTENSO)) ultima = achado;
  let data = "";
  if (ultima) {
    const mes = MESES.indexOf(ultima[2].toLocaleLowerCase("pt-BR").replace("marco", "março")) + 1;
    data = `${ultima[1].padStart(2, "0")}/${String(mes).padStart(2, "0")}/${ultima[3]}`;
  }
  record._data = data;
  return data;
}

// Chave de ordenação (AAAA-MM-DD); sem data, vazia.
function dataIso(record) {
  const [dia, mes, ano] = dataDe(record).split("/");
  return ano ? `${ano}-${mes}-${dia}` : "";
}

// "Mais recentes"/"Mais antigas" reordenam por data o que a busca achou (sem data, no fim);
// empates mantêm a ordem de relevância.
function ordenarPorData(entries) {
  if (state.ordem === "relevancia") return entries;
  const sinal = state.ordem === "antigas" ? 1 : -1;
  return entries
    .map((entry, posicao) => ({ entry, posicao, data: dataIso(entry.record) }))
    .sort((a, b) => {
      if (!a.data || !b.data) return (!a.data - !b.data) || a.posicao - b.posicao;
      return sinal * a.data.localeCompare(b.data) || a.posicao - b.posicao;
    })
    .map(({ entry }) => entry);
}

function instanciaCurta(record) {
  return (record.decisao_instancia || "").replace(/^Decisão de\s+/i, "") || "Decisão";
}

function leiDe(record) {
  const auto = record.autos?.[0];
  return auto?.dispositivo_legal_transgredido || auto?.lei || "";
}

// Similaridade da IA (cosseno) como rótulo, não como número.
function similaridadeHtml(score) {
  if (!score) return "";
  if (score >= 0.75) return '<span class="sim sim-forte">muito parecido</span>';
  if (score >= 0.55) return '<span class="sim">parecido</span>';
  return '<span class="sim">relacionado</span>';
}

function skeletonHtml(quantos = 6) {
  const cartao = `
    <div class="skeleton" aria-hidden="true">
      <div class="skeleton-linha curta"></div>
      <div class="skeleton-linha grossa media"></div>
      <div class="skeleton-linha"></div>
      <div class="skeleton-linha media"></div>
    </div>`;
  return `<span class="sr-only">Buscando…</span>${cartao.repeat(quantos)}`;
}

function formatarNumero(valor) {
  return Number(valor).toLocaleString("pt-BR");
}

function atualizarNumeros(votos, autos) {
  els.stats.textContent = `${formatarNumero(votos)} decisões · ${formatarNumero(autos)} autos`;
  if (els.numVotos) els.numVotos.textContent = formatarNumero(votos);
  if (els.numAutos) els.numAutos.textContent = formatarNumero(autos);
}

// A home aparece até a primeira busca (ou filtro); depois, lista e detalhe.
function atualizarHome() {
  const ativo = Boolean(
    state.query ||
      state.month ||
      state.year ||
      state.resultado !== "todos" ||
      state.instancia !== "todas" ||
      state.ordem !== "relevancia" ||
      state.selected
  );
  document.body.classList.toggle("tem-busca", ativo);
}

// Resultados e métricas do modelo publicado; no modo estático o modelo leve já é
// baixado para os casos semelhantes, então sai junto com o acervo.
async function carregarDadosIA() {
  try {
    const [resultados, avaliacao] = await Promise.all([IA.resultados(), IA.avaliacao()]);
    state.iaResultados = resultados;
    for (const elemento of document.querySelectorAll("[data-metrica]")) {
      const valor = avaliacao[elemento.dataset.metrica];
      if (typeof valor === "number") elemento.textContent = `${Math.round(valor * 100)}%`;
    }
    if (state.items.length) renderResults();
    if (state.selected) renderDetailTags(state.selected);
  } catch {
    // Sem os arquivos da IA o site segue sem as etiquetas vindas do modelo.
  }
}

function hiddenDatePhrase() {
  if (state.month && state.year) return normalize(`${state.month} de ${state.year}`).trim();
  if (state.year) return normalize(`de ${state.year}`).trim();
  return "";
}

function driveViewUrl(fileId) {
  return `https://drive.google.com/file/d/${encodeURIComponent(fileId)}/view`;
}

function drivePreviewUrl(fileId) {
  return `https://drive.google.com/file/d/${encodeURIComponent(fileId)}/preview`;
}

function localFileUrl(fileId) {
  return `${API_BASE}/api/file/${encodeURIComponent(fileId)}`;
}

function decorate(record) {
  const fileId = record.file_id;
  // A extensão vem do nome do arquivo: o caminho local não é publicado.
  const ext = record.ext || (record.nome_arquivo || "").match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase() || "";
  const publicFileId = record.drive_file_id_publico || record.public_drive_file_id || "";
  record.ext = ext;
  record.file_url = localFileUrl(fileId);
  if (publicFileId) {
    record.drive_view_url = driveViewUrl(publicFileId);
    record.drive_preview_url = drivePreviewUrl(publicFileId);
  }
  record.tem_arquivo_publico = Boolean(publicFileId);
  return record;
}

function searchBlob(record) {
  if (record._search_blob) return record._search_blob;
  const autos = (record.autos || [])
    .map((auto) =>
      [
        auto.numero,
        auto.autuado,
        auto.infracao,
        auto.dispositivo_legal_transgredido,
        auto.local_constatacao,
        auto.lei,
      ]
        .filter(Boolean)
        .join(" ")
    )
    .join(" ");
  record._search_blob = normalize(
    [
      record.nome_arquivo,
      record.decisao_instancia,
      record.protocolo,
      record.assunto,
      autos,
      record.texto,
    ]
      .filter(Boolean)
      .join("\n")
  );
  return record._search_blob;
}

function dateFilterMatches(record) {
  const datePhrase = hiddenDatePhrase();
  if (!datePhrase) return true;
  return searchBlob(record).includes(datePhrase);
}

function scoreRecord(record, terms, phrase) {
  if (!dateFilterMatches(record)) return 0;
  if (!terms.length) return 1;
  const title = normalize(record.nome_arquivo || "");
  const subject = normalize(record.assunto || "");
  const autos = normalize((record.autos || []).map((auto) => Object.values(auto).join(" ")).join(" "));
  const blob = searchBlob(record);
  let score = 0;
  if (state.modoEfetivo === "phrase") {
    if (!blob.includes(phrase)) return 0;
    if (title.includes(phrase)) score += 30;
    if (subject.includes(phrase)) score += 22;
    if (autos.includes(phrase)) score += 16;
    score += 8 + terms.length;
    for (const term of terms) {
      if (title.includes(term)) score += 2;
      if (subject.includes(term)) score += 2;
      if (autos.includes(term)) score += 1;
    }
    return score;
  }
  if (!terms.every((term) => blob.includes(term))) return 0;
  for (const term of terms) {
    if (title.includes(term)) score += 10;
    if (subject.includes(term)) score += 7;
    if (autos.includes(term)) score += 5;
    score += 1;
  }
  return score;
}

function makeSnippet(record, terms, phrase) {
  const source = record.assunto || record.texto || tituloPublico(record);
  if (!terms.length) return escapeHtml(source.slice(0, 360));
  const normalized = normalize(source);
  let index = state.modoEfetivo === "phrase" ? normalized.indexOf(phrase) : -1;
  if (index === -1) {
    for (const term of terms) {
      index = normalized.indexOf(term);
      if (index !== -1) break;
    }
  }
  const start = Math.max(index - 130, 0);
  const raw = source.slice(start, start + 420);
  const prefix = start > 0 ? "..." : "";
  return prefix + highlight(raw, highlightNeedles(terms));
}

// O que marcar no texto: a expressão inteira (Expressão), cada palavra (Palavras) ou,
// na busca por significado, só as palavras de 4+ letras da consulta. Termo a termo,
// "mesas e cadeiras" marcaria cada "e" do texto.
function highlightNeedles(terms) {
  if (!terms.length) return terms;
  if (state.modoEfetivo === "semantic") return terms.filter((term) => term.length >= 4);
  if (state.modoEfetivo === "phrase") return [normalize(state.query).trim()];
  return terms;
}

// A IA só lê palavras: consulta com número (auto, protocolo, artigo) vai direto
// para a busca por expressão, e a sem nenhum termo conhecido pela IA também.
function pedeExpressao(query) {
  return /\d/.test(query);
}

// As decisões do acervo começam em 2020; as poucas datas anteriores são exceções.
const ANO_INICIAL = 2020;

// Preenchido no início, nos dois modos (API e estático): o filtro não depende do acervo em memória.
function fillYearFilter() {
  const currentYear = new Date().getFullYear();
  const years = [];
  for (let year = currentYear; year >= ANO_INICIAL; year -= 1) {
    years.push(String(year));
  }
  els.year.innerHTML = '<option value="">Todos</option>' + years.map((year) => `<option value="${year}">${year}</option>`).join("");
}

function highlight(value, terms) {
  const source = String(value || "");
  const needles = [...new Set(terms.map(normalize).filter(Boolean))].sort(
    (a, b) => b.length - a.length
  );
  if (!source || !needles.length) return escapeHtml(source);

  let normalized = "";
  const starts = [];
  const ends = [];
  let offset = 0;
  for (const character of source) {
    const start = offset;
    offset += character.length;
    const folded = normalize(character);
    normalized += folded;
    for (let index = 0; index < folded.length; index += 1) {
      starts.push(start);
      ends.push(offset);
    }
  }

  const ranges = [];
  for (const needle of needles) {
    let from = 0;
    while (from < normalized.length) {
      const index = normalized.indexOf(needle, from);
      if (index === -1) break;
      ranges.push([starts[index], ends[index + needle.length - 1]]);
      from = index + needle.length;
    }
  }

  if (!ranges.length) return escapeHtml(source);
  ranges.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged = [];
  for (const range of ranges) {
    const previous = merged.at(-1);
    if (previous && range[0] <= previous[1]) {
      previous[1] = Math.max(previous[1], range[1]);
    } else {
      merged.push([...range]);
    }
  }

  let html = "";
  let cursor = 0;
  for (const [start, end] of merged) {
    html += escapeHtml(source.slice(cursor, start));
    html += `<mark>${escapeHtml(source.slice(start, end))}</mark>`;
    cursor = end;
  }
  return html + escapeHtml(source.slice(cursor));
}

function scrollToFirstHighlight() {
  window.requestAnimationFrame(() => {
    const firstMatch = els.preview.querySelector("mark");
    if (firstMatch) firstMatch.scrollIntoView({ block: "center", inline: "nearest" });
  });
}

function debounce(fn, wait = 250) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function apiAvailable() {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 600);
    const response = await fetch(`${API_BASE}/api/stats`, { signal: controller.signal });
    clearTimeout(timer);
    return response.ok;
  } catch {
    return false;
  }
}

async function loadStaticData() {
  if (state.records.length || state.loadingData) return;
  state.loadingData = true;
  els.stats.textContent = "Carregando o acervo…";
  const response = await fetch(DATA_URL);
  if (!response.ok) throw new Error(`Não foi possível carregar ${DATA_URL}`);
  const text = await response.text();
  const records = [];
  for (const line of text.split(/\n+/)) {
    if (!line.trim()) continue;
    const record = decorate(JSON.parse(line));
    records.push(record);
    state.byId.set(record.file_id, record);
  }
  state.records = records;
  state.loadingData = false;
  const autos = records.reduce((sum, record) => sum + (record.autos?.length || 0), 0);
  atualizarNumeros(records.length, autos);
}

// Manifesto dos PDFs dos autos, baixados do SIF. Dois formatos aceitos:
//   {"autos": ["20220057378AI", ...]}            -> PDFs em Autos/
//   {"modo":"drive","autos":{"AUTO":"file_id"}}  -> PDFs no Google Drive
// Sem o manifesto o site segue funcionando: o link aponta para o auto no SIF.
async function loadAutosManifest() {
  try {
    const response = await fetch(AUTOS_MANIFEST_URL, { cache: "no-cache" });
    if (!response.ok) return;
    const manifest = await response.json();
    const autos = manifest.autos;
    if (Array.isArray(autos)) {
      state.autosLocais = new Set(autos);
    } else if (autos && typeof autos === "object") {
      state.autosDrive = new Map(Object.entries(autos));
    }
  } catch (error) {
    state.autosLocais = null;
    state.autosDrive = null;
  }
}

// URL do auto: Drive > PDF local. Sem nenhum dos dois, renderAutos aponta para o SIF.
function autoHref(chave) {
  const driveId = state.autosDrive?.get(chave);
  if (driveId) return `https://drive.google.com/file/d/${encodeURIComponent(driveId)}/view`;
  if (state.autosLocais?.has(chave)) return `${AUTOS_DIR}/${chave}.pdf`;
  return null;
}

async function init() {
  fillYearFilter();
  // O manifesto dos autos só serve aos links do detalhe: baixa em paralelo, sem segurar a busca.
  loadAutosManifest().then(() => {
    if (state.selected) els.autos.innerHTML = renderAutos(state.selected.autos || []);
  });
  if (await apiAvailable()) {
    state.mode = "api";
    // A busca por significado ordena o acervo no navegador; no modo API ele não está em memória.
    els.searchMode.querySelector('option[value="semantic"]')?.remove();
    state.searchMode = els.searchMode.value;
    const stats = await fetchJson(`${API_BASE}/api/stats`);
    atualizarNumeros(stats.votos, stats.autos);
  } else {
    state.mode = "static";
    await loadStaticData();
    carregarDadosIA();
  }
  await runSearch();
}

function searchUrl(fetchOffset) {
  const params = new URLSearchParams({
    q: state.query,
    resultado: state.resultado,
    instancia: state.instancia,
    modo: state.searchMode,
    mes: state.month,
    ano: state.year,
    ordem: state.ordem,
    limit: String(state.limit),
    offset: String(fetchOffset),
  });
  return `${API_BASE}/api/search?${params.toString()}`;
}

async function runSearch({ append = false, keepOffset = false } = {}) {
  atualizarHome();
  if (!append && !keepOffset) {
    state.offset = 0;
  }
  if (!append) {
    state.items = [];
    els.results.innerHTML = skeletonHtml();
  }

  let fetchOffset = state.offset;
  if (append) {
    fetchOffset = state.offset + state.items.length;
  }

  let semantic = state.mode === "static" && state.searchMode === "semantic" && state.query;
  let semanticFiltered = null;
  state.iaRecurso = "";
  if (semantic && pedeExpressao(state.query)) {
    semantic = false;
    state.iaRecurso = "numero";
  }
  if (state.mode === "static") await garantirResultadosIA();
  if (semantic) {
    await loadStaticData();
    semanticFiltered = await semanticEntries();
    if (!state.iaTermos) {
      semantic = false;
      state.iaRecurso = "desconhecido";
    }
  }
  state.modoEfetivo = semantic ? "semantic" : state.searchMode === "semantic" ? "phrase" : state.searchMode;

  if (state.mode === "api") {
    const data = await fetchJson(searchUrl(fetchOffset));
    state.total = data.total;
    state.items = append ? [...state.items, ...data.items.map(decorate)] : data.items.map(decorate);
  } else if (semantic) {
    const filtered = ordenarPorData(semanticFiltered);
    state.total = filtered.length;
    // Sem destaque de termos: aqui o que aproxima as decisões é o assunto, não as palavras.
    const pageItems = filtered.slice(fetchOffset, fetchOffset + state.limit).map((entry) => ({
      ...entry.record,
      ia_similaridade: entry.score,
      trecho: makeSnippet(entry.record, [], ""),
    }));
    state.items = append ? [...state.items, ...pageItems] : pageItems;
  } else {
    state.iaInfracao = null;
    await loadStaticData();
    const terms = tokenize(state.query);
    const phrase = normalize(state.query).trim();
    const filtered = ordenarPorData(
      state.records
        .filter((record) => state.instancia === "todas" || record.instancia === state.instancia)
        .filter(resultadoConfere)
        .map((record) => ({ record, score: scoreRecord(record, terms, phrase) }))
        .filter((entry) => entry.score > 0)
        .sort((a, b) => b.score - a.score || a.record.nome_arquivo.localeCompare(b.record.nome_arquivo, "pt-BR"))
    );
      
    state.total = filtered.length;
    
    const pageItems = filtered.slice(fetchOffset, fetchOffset + state.limit).map((entry) => ({
      ...entry.record,
      trecho: makeSnippet(entry.record, terms, phrase),
    }));

    state.items = append ? [...state.items, ...pageItems] : pageItems;
  }

  renderResults();
}

// Ordena o acervo pela proximidade de significado com a consulta (modelo em ia.js).
async function semanticEntries() {
  const { ids, similaridades, infracao, termosConhecidos } = await IA.buscar(state.query);
  state.iaInfracao = infracao;
  state.iaTermos = termosConhecidos;
  const entries = [];
  for (let i = 0; i < ids.length; i += 1) {
    const record = state.byId.get(ids[i]);
    if (!record || similaridades[i] <= 0) continue;
    if (state.instancia !== "todas" && record.instancia !== state.instancia) continue;
    if (!resultadoConfere(record)) continue;
    if (!dateFilterMatches(record)) continue;
    entries.push({ record, score: similaridades[i] });
  }
  entries.sort((a, b) => b.score - a.score);
  return entries.slice(0, IA_MAX_RESULTADOS);
}

function renderIaHint() {
  const ativo = state.mode === "static" && state.searchMode === "semantic" && state.query;
  els.iaHint.hidden = !ativo;
  if (!ativo) return;
  if (state.iaRecurso) {
    els.iaHint.textContent =
      state.iaRecurso === "numero"
        ? "Consulta com número: resultados da busca por expressão exata."
        : "A IA não conhece os termos da consulta: resultados da busca por expressão exata.";
    return;
  }
  const infracao = state.iaInfracao;
  const provavel =
    infracao && infracao.probabilidade >= 0.35
      ? ` Infração provável: ${emFrase(infracao.nome)} (${Math.round(infracao.probabilidade * 100)}%).`
      : "";
  els.iaHint.innerHTML = `${icone("faisca", "icon icon-sm")}<span>${state.ordem === "relevancia" ? "Ordenado por proximidade de significado." : "Os mais próximos em significado, por data."}${escapeHtml(provavel)} <a href="ia.html">Como funciona</a></span>`;
}

function renderResults() {
  renderIaHint();
  const shown = state.items.length;
  const endOfShown = state.offset + shown;
  els.resultCount.textContent = state.total
    ? `${(state.offset + 1).toLocaleString("pt-BR")}–${endOfShown.toLocaleString("pt-BR")} de ${state.total.toLocaleString("pt-BR")} resultados`
    : "Nenhum resultado";

  if (state.total > state.limit) {
    els.paginationBar.hidden = false;
    const startPage = Math.floor(state.offset / state.limit) + 1;
    const endPage = Math.floor((state.offset + shown - 1) / state.limit) + 1;
    const totalPages = Math.ceil(state.total / state.limit);

    if (startPage === endPage) {
      els.pageInfo.textContent = `Página ${startPage} de ${totalPages}`;
    } else {
      els.pageInfo.textContent = `Páginas ${startPage}-${endPage} de ${totalPages}`;
    }

    els.pagePrev.disabled = state.offset === 0;
    els.pageNext.disabled = endOfShown >= state.total;
  } else {
    if (els.paginationBar) els.paginationBar.hidden = true;
  }

  if (!shown) {
    els.results.innerHTML = '<div class="empty-list">Nenhuma decisão encontrada. Tente outras palavras ou outro modo de busca.</div>';
    return;
  }

  els.results.innerHTML = state.items
    .map((item) => {
      const active = state.selected?.file_id === item.file_id ? " active" : "";
      const autos = (item.autos || []).slice(0, 4).map((auto) => `<span class="chip">${escapeHtml(auto.numero)}</span>`).join("");
      const meta = [instanciaCurta(item), dataDe(item), item.protocolo || "sem protocolo"].filter(Boolean);
      const lei = leiDe(item);
      return `
        <button class="result${active}" type="button" data-file-id="${escapeHtml(item.file_id)}"${active ? ' aria-current="true"' : ""}>
          <span class="result-topo">
            ${etiquetaHtml(item)}
            <span class="result-meta">${escapeHtml(meta.join(" · "))}</span>
            ${similaridadeHtml(item.ia_similaridade)}
          </span>
          <span class="result-title">${escapeHtml(tituloPublico(item))}</span>
          ${lei ? `<span class="result-lei">${icone("balanca", "icon icon-sm")}<span>${escapeHtml(lei)}</span></span>` : ""}
          <span class="result-snippet">${state.mode === "api" ? snippetHtml(item.trecho || "") : item.trecho || ""}</span>
          ${autos ? `<span class="result-autos">${autos}</span>` : ""}
        </button>
      `;
    })
    .join("");
}

async function selectVoto(fileId) {
  if (state.mode === "api") {
    state.selected = decorate(await fetchJson(`${API_BASE}/api/voto/${encodeURIComponent(fileId)}`));
  } else {
    state.selected = state.byId.get(fileId);
  }
  state.previewMode = chooseInitialPreviewMode(state.selected);
  renderResults();
  renderDetail();
}

function renderDetailTags(item) {
  const etiqueta = ETIQUETAS[resultadoDe(item)];
  els.detailResultado.hidden = !etiqueta;
  if (etiqueta) {
    els.detailResultado.className = `tag ${etiqueta[1]}`;
    els.detailResultado.textContent = etiqueta[0];
  }
}

function renderDetailMeta(item) {
  const autos = item.autos || [];
  const campos = [
    ["Processo", item.protocolo || "—"],
    ["Instância", instanciaCurta(item)],
    ["Data", dataDe(item) || "—"],
    ["Autos", autos.length ? String(autos.length) : "—"],
    ["Lei", autos[0]?.lei || "—"],
  ];
  els.detailMeta.innerHTML = campos
    .map(([rotulo, valor]) => `<div><dt>${rotulo}</dt><dd>${escapeHtml(valor)}</dd></div>`)
    .join("");
}

function linkDaDecisao(fileId) {
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = "";
  url.searchParams.set("voto", fileId);
  return url.toString();
}

function renderDetail() {
  const item = state.selected;
  if (!item) {
    els.empty.hidden = false;
    els.empty.classList.remove("is-hidden");
    els.detail.hidden = true;
    return;
  }

  els.empty.classList.add("is-hidden");
  window.setTimeout(() => {
    if (state.selected) els.empty.hidden = true;
  }, 220);
  els.detail.hidden = false;
  els.detailPane.scrollTop = 0;
  els.detailInstance.textContent = item.decisao_instancia;
  renderDetailTags(item);
  els.detailTitle.textContent = tituloPublico(item);
  els.detailSubtitle.textContent = item.assunto || item.protocolo || "";
  if (item.tem_arquivo_publico) {
    els.openFile.href = item.drive_view_url;
    els.openFile.removeAttribute("aria-disabled");
    els.openFile.innerHTML = `${icone("externo")}Abrir documento`;
  } else {
    els.openFile.removeAttribute("href");
    els.openFile.setAttribute("aria-disabled", "true");
    els.openFile.textContent = "Sem arquivo público";
  }
  els.copyLink.querySelector("span").textContent = "Copiar link";
  renderDetailMeta(item);
  els.autos.innerHTML = renderAutos(item.autos || []);
  renderSimilares(item);
  renderPreview();
}

async function recordById(fileId) {
  const local = state.byId.get(fileId);
  if (local) return local;
  if (state.mode !== "api") return null;
  try {
    return decorate(await fetchJson(`${API_BASE}/api/voto/${encodeURIComponent(fileId)}`));
  } catch {
    return null;
  }
}

// Casos semelhantes: vizinhos mais próximos no espaço aprendido pelo modelo (ia.js).
// Se os arquivos da IA não existirem, o bloco simplesmente não aparece.
async function renderSimilares(item) {
  els.similares.hidden = true;
  els.similares.innerHTML = "";
  let vizinhos;
  try {
    vizinhos = await IA.semelhantes(item.file_id, IA_SIMILARES);
  } catch {
    return;
  }
  const registros = await Promise.all(vizinhos.map((vizinho) => recordById(vizinho.id)));
  if (state.selected?.file_id !== item.file_id) return;
  const linhas = vizinhos
    .map((vizinho, i) => ({ ...vizinho, record: registros[i] }))
    .filter((vizinho) => vizinho.record);
  if (!linhas.length) return;

  const contagem = new Map();
  for (const linha of linhas) {
    if (linha.resultado) contagem.set(linha.resultado, (contagem.get(linha.resultado) || 0) + 1);
  }
  const resumo = [...contagem].map(([resultado, n]) => `${n} ${resultado}`).join(" · ");
  // A infração só aparece na linha quando é diferente da decisão aberta; repetir não informa nada.
  const infracaoDe = (record) => (record.autos?.[0]?.infracao || "").toLocaleUpperCase("pt-BR");
  const infracaoAtual = infracaoDe(item);
  els.similares.innerHTML = `
    <div class="similares-head">
      <strong>Casos semelhantes</strong>
      <span class="badge">IA</span>
      <span class="similares-resumo">${escapeHtml(resumo)}</span>
      <a href="ia.html">Como funciona</a>
    </div>
    <div class="similares-lista">
    ${linhas
      .map(
        (linha) => `
      <button class="similar" type="button" data-file-id="${escapeHtml(linha.id)}">
        <span class="similar-title">${escapeHtml(tituloPublico(linha.record))}</span>
        <span class="similar-meta">${escapeHtml(linha.record.decisao_instancia)}${
          ETIQUETAS[linha.resultado] ? ` <span class="tag ${ETIQUETAS[linha.resultado][1]}">${ETIQUETAS[linha.resultado][0]}</span>` : ""
        }</span>
        ${
          infracaoDe(linha.record) && infracaoDe(linha.record) !== infracaoAtual
            ? `<span class="similar-infracao">${escapeHtml(infracaoResumida(infracaoDe(linha.record)))}</span>`
            : ""
        }
      </button>`
      )
      .join("")}
    </div>
  `;
  els.similares.hidden = false;
}

function renderAutos(autos = []) {
  if (!autos.length) return '<div class="auto-row"><span class="muted">Nenhum auto citado no assunto da decisão.</span></div>';
  return autos
    .map(
      (auto) => {
        let numeroHtml = `<strong>${escapeHtml(auto.numero)}</strong>`;
        let badge = auto.pdf_encontrado ? "SIF" : "sem PDF";
        if (auto.numero) {
          const clean = String(auto.numero).replace(/[^a-z0-9]/gi, "");
          const match = clean.match(/^(\d+)([a-z]*)$/i);
          if (match) {
            const chave = clean.toUpperCase();
            let href = autoHref(chave);
            if (href) {
              badge = "PDF";
            } else {
              // Página do auto no SIF legado: abre para quem tem login no SIF.
              href = `https://sif.pbh.gov.br/gerir-autos/legado/pdf/${encodeURIComponent(chave)}`;
            }
            numeroHtml = `<a href="${href}" target="_blank" rel="noreferrer" class="auto-link"><strong>${escapeHtml(auto.numero)}</strong></a>`;
          }
        }

        return `
      <div class="auto-row">
        <div>
          ${numeroHtml}
          <span class="badge">${badge}</span>
        </div>
        <div class="auto-fields">
          <div><span>Infração</span> ${escapeHtml(emFrase(auto.infracao) || "—")}</div>
          <div><span>Dispositivo</span> ${escapeHtml(auto.dispositivo_legal_transgredido || "—")}</div>
          <div><span>Local</span> ${escapeHtml(auto.local_constatacao || "—")}</div>
        </div>
      </div>
    `;
      }
    )
    .join("");
}

function autosLabel(autos = []) {
  if (!autos.length) return "sem auto";
  return autos.map((auto) => auto.numero).join(", ");
}

function prefersTextPreview(item) {
  return ["doc", "docx", "txt", "rtf"].includes((item.ext || "").toLowerCase());
}

function previewKindLabel(item) {
  if (prefersTextPreview(item)) return "prévia textual";
  return "prévia do arquivo";
}

function chooseInitialPreviewMode(item) {
  if (prefersTextPreview(item)) return "text";
  return "file";
}

function renderPreview() {
  const item = state.selected;
  if (!item) return;

  const needles = highlightNeedles(tokenize(state.query));
  const isFilePreview = state.previewMode === "file";
  els.showFile.classList.toggle("active", isFilePreview);
  els.showText.classList.toggle("active", !isFilePreview);
  els.showText.textContent = needles.length ? "Texto com destaques" : "Texto";
  els.showFile.disabled = !item.tem_arquivo_publico;
  els.previewLabel.textContent = `${(item.ext || "arquivo").toUpperCase()} · ${previewKindLabel(item)} · ${autosLabel(item.autos || [])}`;

  if (isFilePreview && item.tem_arquivo_publico) {
    els.preview.innerHTML = `<iframe title="Prévia do arquivo" src="${escapeHtml(item.drive_preview_url)}"></iframe>`;
    return;
  }

  const text = item.texto_preview || item.texto || "Texto não disponível.";
  let notice = "";
  if (!item.tem_arquivo_publico) {
    notice = "Arquivo ainda não encontrado na pasta pública do Drive. Exibindo prévia textual extraída do índice.\n\n";
  } else if (prefersTextPreview(item)) {
    notice = "Prévia textual extraída do Word/texto. Use “Abrir inteiro” para ver o arquivo original no Drive.\n\n";
  }
  if (needles.length) {
    notice += "Termos da busca destacados em amarelo.\n\n";
  }
  els.preview.innerHTML = `<div class="text-preview">${escapeHtml(notice)}${highlight(text, needles)}</div>`;
  scrollToFirstHighlight();
}

els.form.addEventListener("submit", (event) => {
  event.preventDefault();
  state.query = els.input.value.trim();
  state.resultado = els.resultado.value;
  state.instancia = els.instance.value;
  state.searchMode = els.searchMode.value;
  state.month = els.month.value;
  state.year = els.year.value;
  runSearch();
});

els.input.addEventListener(
  "input",
  debounce(() => {
    state.query = els.input.value.trim();
    runSearch();
  }, 300)
);

els.resultado.addEventListener("change", () => {
  state.resultado = els.resultado.value;
  runSearch();
});

els.instance.addEventListener("change", () => {
  state.instancia = els.instance.value;
  runSearch();
});

els.searchMode.addEventListener("change", () => {
  state.searchMode = els.searchMode.value;
  runSearch();
});

els.month.addEventListener("change", () => {
  state.month = els.month.value;
  runSearch();
});

els.year.addEventListener("change", () => {
  state.year = els.year.value;
  runSearch();
});

els.ordem.addEventListener("change", () => {
  state.ordem = els.ordem.value;
  runSearch();
});

els.results.addEventListener("click", (event) => {
  const button = event.target.closest("[data-file-id]");
  if (!button) return;
  selectVoto(button.dataset.fileId);
});

els.similares.addEventListener("click", (event) => {
  const button = event.target.closest("[data-file-id]");
  if (!button) return;
  selectVoto(button.dataset.fileId);
});

els.pageNext.addEventListener("click", () => {
  state.offset = state.offset + state.items.length;
  runSearch({ append: false, keepOffset: true });
  els.results.scrollTo?.({ top: 0 });
});

els.pagePrev.addEventListener("click", () => {
  state.offset = Math.max(0, state.offset - state.limit);
  runSearch({ append: false, keepOffset: true });
  els.results.scrollTo?.({ top: 0 });
});

els.showText.addEventListener("click", () => {
  state.previewMode = "text";
  renderPreview();
});

els.showFile.addEventListener("click", () => {
  state.previewMode = "file";
  renderPreview();
});

for (const botao of document.querySelectorAll("[data-busca]")) {
  botao.addEventListener("click", () => {
    els.input.value = botao.dataset.busca;
    state.query = botao.dataset.busca;
    runSearch();
    els.input.focus({ preventScroll: true });
  });
}

els.copyLink.addEventListener("click", async () => {
  if (!state.selected) return;
  const rotulo = els.copyLink.querySelector("span");
  try {
    await navigator.clipboard.writeText(linkDaDecisao(state.selected.file_id));
    rotulo.textContent = "Link copiado";
  } catch {
    rotulo.textContent = "Não foi possível copiar";
  }
  window.setTimeout(() => (rotulo.textContent = "Copiar link"), 2000);
});

// Link direto para uma decisão (?voto=<file_id>), gerado por "Copiar link".
async function abrirDoLink() {
  const fileId = new URLSearchParams(window.location.search).get("voto");
  if (!fileId) return;
  const record = await recordById(fileId);
  if (!record) return;
  state.selected = record;
  atualizarHome();
  state.previewMode = chooseInitialPreviewMode(record);
  renderResults();
  renderDetail();
}

init().then(abrirDoLink).catch((error) => {
  els.stats.textContent = "Falha ao carregar";
  els.results.innerHTML = `<div class="error">${escapeHtml(error.message)}</div>`;
});
