// Agente de pesquisa: envia a tarefa para POST /api/agente e mostra a resposta, com as citações [n]
// ligadas às fontes, as contagens exatas (por efeito no auto e instância) e o passo a passo do agente.
// Sem a API (ex.: GitHub Pages), avisa.
(() => {
  const API_BASE = (window.JURIS_CONFIG?.API_BASE ?? "").replace(/\/$/, "");
  const SITE_COM_API = "https://omniailab.com.br/site_publico/agente/";
  const ESPERA_MAXIMA = 40000; // o agente tem 24 s; o API Gateway corta em 30

  const $ = (seletor) => document.querySelector(seletor);
  const form = $("#tarefa-form");
  const input = $("#tarefa-input");
  const contador = $("#tarefa-contador");
  const enviar = $("#tarefa-enviar");
  const secao = $("#resposta");
  const carregando = $("#resposta-carregando");
  const carregandoTexto = $("#carregando-texto");
  const aviso = $("#resposta-aviso");
  const texto = $("#resposta-texto");
  const meta = $("#resposta-meta");
  const contagensBloco = $("#contagens-bloco");
  const contagens = $("#contagens");
  const fontesBloco = $("#fontes-bloco");
  const fontesResumo = $("#fontes-resumo");
  const fontes = $("#fontes");
  const rastroBloco = $("#rastro-bloco");
  const rastro = $("#rastro");

  const TIPOS = {
    decisao: ["Decisão", "Abrir a decisão"],
    entendimento: ["Entendimento", "Abrir o Entendimento"],
    legislacao: ["Legislação", "Abrir a norma"],
    contagem: ["Contagem", ""],
  };
  const FERRAMENTAS = {
    buscar_decisoes: "Buscar decisões",
    buscar_entendimento: "Buscar no Entendimento",
    buscar_legislacao: "Buscar legislação",
    contar_resultados: "Contar resultados",
  };
  const EFEITOS = ["mantido", "cancelado", "parcial", "mantido sem análise do mérito", "não se aplica"];
  const INSTANCIAS = { "1a_instancia": "1ª instância", "2a_instancia": "2ª instância" };

  let pedidoAtual = null;
  let relogio = null;

  function escapar(valor) {
    return String(valor ?? "").replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  }

  const numero = (n) => Number(n || 0).toLocaleString("pt-BR");
  const segundos = (ms) =>
    ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} s`;

  function paragrafos(valor) {
    return escapar(valor)
      .split(/\n\s*\n/)
      .map((p) => p.trim())
      .filter(Boolean)
      .map((p) => `<p>${p.replace(/\n/g, "<br />")}</p>`)
      .join("");
  }

  // Parágrafos, **negrito** e [n] ou [n, m] como links para as fontes (o texto já vem escapado).
  function formatar(resposta, total) {
    const link = (n) =>
      n >= 1 && n <= total
        ? `<a class="citacao" href="#fonte-${n}" data-fonte="${n}" aria-label="Fonte ${n}">[${n}]</a>`
        : `[${n}]`;
    return paragrafos(resposta)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\[(\d+(?:\s*[,;]\s*\d+)*)\]/g, (_, lista) =>
        lista
          .split(/\s*[,;]\s*/)
          .map((n) => link(Number(n)))
          .join(""),
      );
  }

  function mostrar(el, conteudo) {
    el.hidden = !conteudo;
    if (conteudo !== undefined) el.innerHTML = conteudo || "";
  }

  function limpar() {
    secao.hidden = false;
    for (const el of [aviso, texto, meta]) mostrar(el, "");
    for (const el of [contagensBloco, fontesBloco, rastroBloco]) el.hidden = true;
    contagens.innerHTML = fontes.innerHTML = rastro.innerHTML = fontesResumo.textContent = "";
    rastroBloco.open = false;
  }

  // ---------- Contagens ----------

  function tabelaDaContagem(c) {
    const colunas = Object.keys(c.por_instancia || {}).filter((i) => INSTANCIAS[i]);
    const variasInstancias = colunas.length > 1;
    const cabecalho = `<tr><th scope="col">Efeito no auto</th>${
      variasInstancias ? `<th scope="col">Total</th>` : ""
    }${colunas.map((i) => `<th scope="col">${INSTANCIAS[i]}</th>`).join("")}</tr>`;
    const linha = (rotulo, valor) =>
      `<tr><th scope="row">${rotulo}</th>${variasInstancias ? `<td>${numero(valor(c))}</td>` : ""}${colunas
        .map((i) => `<td>${numero(valor(c.por_instancia[i]))}</td>`)
        .join("")}</tr>`;
    const linhas = EFEITOS.filter((e) => (c.por_efeito?.[e] || 0) > 0).map((e) =>
      linha(e.charAt(0).toUpperCase() + e.slice(1), (x) => x.por_efeito?.[e]),
    );
    const total = linha("<strong>Decisões</strong>", (x) => x.total);
    const semResultado = linha("Sem resultado lido", (x) => x.sem_resultado);
    return `<div class="contagem-tabela"><table>
      <thead>${cabecalho}</thead>
      <tbody>${total}${linhas.join("")}${semResultado}</tbody>
    </table></div>`;
  }

  function renderizarContagens(lista) {
    contagens.innerHTML = lista
      .map((c) => {
        const [principal, ...outras] = c.infracoes || [];
        const instancia = INSTANCIAS[c.instancia] ? ` · só ${INSTANCIAS[c.instancia]}` : "";
        const somadas = outras.length
          ? `<details class="contagem-infracoes"><summary>Somadas ${outras.length + 1} infrações do mesmo tipo</summary><ul>${(
              c.infracoes || []
            )
              .map((i) => `<li>${escapar(i.infracao)} <span class="muted">(${numero(i.decisoes)})</span></li>`)
              .join("")}</ul></details>`
          : "";
        return `<article class="contagem" id="contagem-${c.n}">
          <header class="contagem-head">
            <span class="fonte-n">${c.n}</span>
            <div><strong>${escapar(principal?.infracao || c.consulta)}</strong>
              <p class="contagem-resumo muted">${numero(c.total)} decisões, ${numero(c.sem_resultado)} sem resultado lido${instancia}</p>
            </div>
          </header>
          ${tabelaDaContagem(c)}
          ${somadas}
        </article>`;
      })
      .join("");
    contagensBloco.hidden = lista.length === 0;
  }

  // ---------- Fontes ----------

  function renderizarFontes(lista) {
    const citadas = lista.filter((f) => f.citada).length;
    fontesResumo.textContent = `${lista.length} ${lista.length === 1 ? "fonte" : "fontes"}, ${citadas} ${
      citadas === 1 ? "citada" : "citadas"
    } na resposta.`;
    fontes.innerHTML = lista
      .map((f) => {
        const [tipo, rotuloLink] = TIPOS[f.tipo] || [f.tipo, "Abrir"];
        const partes = f.titulo.split(" › ");
        const folha = partes.pop();
        const caminho = partes.join(" › ");
        const link =
          f.link && rotuloLink
            ? `<p class="fonte-link"><a href="${escapar(f.link)}" target="_blank" rel="noopener">${rotuloLink}</a></p>`
            : "";
        return `<details class="fonte" id="fonte-${f.n}">
          <summary><span class="fonte-n">${f.n}</span><span class="fonte-titulo">
            <span class="fonte-etiquetas"><span class="tag tag-fonte tag-${escapar(f.tipo)}">${tipo}</span>${
              f.citada ? `<span class="badge">citada</span>` : ""
            }</span>
            <strong>${escapar(folha)}</strong>${caminho ? `<span class="fonte-caminho">${escapar(caminho)}</span>` : ""}
          </span></summary>
          <div class="fonte-texto prose">${paragrafos(f.texto)}${link}</div>
        </details>`;
      })
      .join("");
    fontesBloco.hidden = lista.length === 0;
  }

  // ---------- Passo a passo ----------

  function argumentos(args) {
    return Object.entries(args || {})
      .filter(([, v]) => v !== "" && v !== null && v !== undefined)
      .map(([k, v]) => `<code>${escapar(k)}: ${escapar(typeof v === "string" ? `"${v}"` : v)}</code>`)
      .join(" ");
  }

  function renderizarRastro(passos) {
    // O nome do modelo só aparece quando o reserva assumiu (mais de um modelo na tarefa).
    const nomes = passos.filter((p) => p.tipo === "modelo" && p.modelo).map((p) => p.modelo);
    const variosModelos = new Set(nomes).size > 1;
    rastro.innerHTML = passos
      .map((p) => {
        const tempo = `<span class="rastro-tempo muted">${segundos(p.duracao_ms)}</span>`;
        const erro = p.erro ? `<p class="rastro-erro">Erro: ${escapar(p.erro)}</p>` : "";
        if (p.tipo === "modelo") {
          const acao = p.pedidas?.length
            ? `pediu ${p.pedidas.map((n) => `<strong>${escapar(FERRAMENTAS[n] || n)}</strong>`).join(", ")}`
            : p.erro
              ? "não respondeu"
              : "escreveu a resposta";
          const tokens = p.tokens ? ` · ${numero(p.tokens)} tokens` : "";
          const qual = variosModelos && p.modelo ? ` <span class="muted">(${escapar(p.modelo)})</span>` : "";
          return `<li class="rastro-passo rastro-modelo"><div><span class="rastro-quem">Modelo</span>${qual} ${acao}<span class="muted">${tokens}</span>${erro}</div>${tempo}</li>`;
        }
        const resultados =
          p.resultados === null || p.resultados === undefined
            ? ""
            : ` → ${numero(p.resultados)} ${p.resultados === 1 ? "resultado" : "resultados"}`;
        return `<li class="rastro-passo rastro-ferramenta"><div><span class="rastro-quem">${escapar(
          FERRAMENTAS[p.ferramenta] || p.ferramenta,
        )}</span>${resultados}<div class="rastro-args">${argumentos(p.argumentos)}</div>${erro}</div>${tempo}</li>`;
      })
      .join("");
    rastroBloco.hidden = passos.length === 0;
  }

  // ---------- Resposta ----------

  function renderizar(dados) {
    limpar();
    if (dados.aviso) mostrar(aviso, escapar(dados.aviso));
    if (dados.resposta) mostrar(texto, formatar(dados.resposta, (dados.fontes || []).length));
    const consultas = `${dados.passos} ${dados.passos === 1 ? "consulta" : "consultas"} ao acervo`;
    // Sem resposta, a IA não escreveu nada, mesmo que tenha sido chamada (e falhado).
    const modelos = dados.modelos || [];
    const reserva =
      modelos.length > 1
        ? `, modelo reserva que assumiu no lugar de ${escapar(modelos[0])}`
        : ", que escolheu as consultas";
    const quem =
      dados.modo === "agente"
        ? dados.resposta
          ? `Resposta escrita por IA (${escapar(dados.modelo)})${reserva}`
          : `Consultas escolhidas por IA (${escapar(dados.modelo)}), sem resposta escrita`
        : dados.resposta
          ? `Consultas por roteiro fixo; resposta escrita por IA (${escapar(dados.modelo)})`
          : "Consultas por roteiro fixo, sem IA";
    mostrar(meta, `${quem} · ${consultas} · ${segundos(dados.duracao_ms)}`);
    renderizarContagens(dados.contagens || []);
    renderizarFontes(dados.fontes || []);
    renderizarRastro(dados.rastro || []);
  }

  function erro(mensagem) {
    limpar();
    mostrar(aviso, mensagem);
  }

  function pararRelogio() {
    clearInterval(relogio);
    relogio = null;
  }

  async function analisar(tarefa) {
    pedidoAtual?.abort();
    const controle = new AbortController();
    pedidoAtual = controle;
    const prazo = setTimeout(() => controle.abort(), ESPERA_MAXIMA);

    limpar();
    carregando.hidden = false;
    secao.setAttribute("aria-busy", "true");
    enviar.disabled = true;
    const inicio = Date.now();
    carregandoTexto.textContent = "O agente está consultando o acervo…";
    pararRelogio();
    relogio = setInterval(() => {
      const s = Math.round((Date.now() - inicio) / 1000);
      carregandoTexto.textContent = `O agente está consultando o acervo… ${s} s`;
    }, 1000);
    try {
      const resposta = await fetch(`${API_BASE}/api/agente`, {
        method: "POST",
        signal: controle.signal,
        headers: { Accept: "application/json", "Content-Type": "application/json" },
        body: JSON.stringify({ tarefa, rastro: true }),
      });
      const tipo = resposta.headers.get("content-type") || "";
      if (!tipo.includes("application/json")) {
        // Site estático (GitHub Pages): não há API para responder.
        erro(`O agente precisa do servidor do site. Use em <a href="${SITE_COM_API}">omniailab.com.br</a>.`);
        return;
      }
      const dados = await resposta.json();
      if (resposta.status === 429) {
        erro("Muitas análises ao mesmo tempo. Aguarde alguns segundos e tente de novo.");
      } else if (resposta.status === 422) {
        erro("Escreva a tarefa com pelo menos 10 caracteres (no máximo 1.000).");
      } else if (!resposta.ok) {
        erro(escapar(dados?.erro?.mensagem || "Não foi possível analisar agora. Tente de novo em instantes."));
      } else {
        renderizar(dados);
      }
    } catch (e) {
      if (controle !== pedidoAtual) return; // substituída por outra tarefa
      erro(
        e.name === "AbortError"
          ? "A análise demorou demais. Tente de novo em instantes."
          : "Sem conexão com o servidor. Confira a internet e tente de novo.",
      );
    } finally {
      clearTimeout(prazo);
      if (controle === pedidoAtual) {
        pararRelogio();
        carregando.hidden = true;
        secao.setAttribute("aria-busy", "false");
        enviar.disabled = false;
      }
    }
  }

  function contar() {
    contador.textContent = `${input.value.length}/1000`;
  }

  input.addEventListener("input", contar);
  // Ctrl+Enter (ou Cmd+Enter) envia; Enter sozinho quebra a linha.
  input.addEventListener("keydown", (evento) => {
    if (evento.key === "Enter" && (evento.ctrlKey || evento.metaKey)) form.requestSubmit();
  });

  form.addEventListener("submit", (evento) => {
    evento.preventDefault();
    const tarefa = input.value.trim();
    if (tarefa.length < 10) {
      input.focus();
      erro("Escreva a tarefa com pelo menos 10 caracteres.");
      return;
    }
    const params = new URLSearchParams(location.search);
    params.set("q", tarefa);
    history.replaceState(null, "", `${location.pathname}?${params}`);
    analisar(tarefa);
  });

  for (const botao of document.querySelectorAll("[data-tarefa]")) {
    botao.addEventListener("click", () => {
      input.value = botao.dataset.tarefa;
      contar();
      form.requestSubmit();
    });
  }

  // Clicar em [n] abre a fonte (ou a contagem) e rola até ela.
  texto.addEventListener("click", (evento) => {
    const link = evento.target.closest("[data-fonte]");
    if (!link) return;
    const n = link.dataset.fonte;
    const contagem = document.querySelector(`#contagem-${n}`);
    if (contagem) {
      evento.preventDefault();
      contagem.scrollIntoView({ behavior: "smooth", block: "start" });
      return;
    }
    const alvo = document.querySelector(`#fonte-${n}`);
    if (alvo) alvo.open = true;
  });

  // Link compartilhável: ?q=tarefa já analisa ao abrir.
  const inicial = new URLSearchParams(location.search).get("q");
  if (inicial) {
    input.value = inicial;
    contar();
    analisar(inicial.trim());
  }
})();
