// Controle de ativos: lista de colaboradores do M365 com o que cada um tem em posse, painel do
// colaborador (incluir, corrigir, trocar, upgrade, dar baixa, anexar termo assinado), análises e importação de planilha.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const cfg = JSON.parse($("#dados-controle").textContent);
  const ATIVOS = new Set(cfg.tipos_ativo);
  const COLUNAS = [["Notebook", ["Notebook"]], ["Desktop", ["Desktop"]], ["Monitor", ["Monitor"]],
                   ["Mouse", ["Mouse", "Kit Mouse e Teclado"]], ["Teclado", ["Teclado", "Kit Mouse e Teclado"]]];
  const ICONES = { Notebook: "💻", Desktop: "🖥️", Monitor: "🖵", Mouse: "🖱️", Teclado: "⌨️", "Kit Mouse e Teclado": "⌨️",
                   Headset: "🎧", Carregador: "🔌", "Cabo de energia": "🔌", "Adaptador VGA": "🔗", "HUB USB": "🔗" };
  const UPGRADES = cfg.upgrades, COMPUTADORES = new Set(cfg.computadores);
  const PERIF_UPGRADE = new Set(Object.values(UPGRADES).filter(u => u.tipo).map(u => u.tipo));
  const podeUpgrade = i => COMPUTADORES.has(i.tipo) || PERIF_UPGRADE.has(i.tipo);
  const virgula = n => String(n).replace(".", ",");
  const brData = iso => iso ? iso.slice(0, 10).split("-").reverse().join("/") : "";
  const hojeIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });

  let lista = [], catalogo = {}, atual = null, filtroKpi = null;

  async function api(url, opcoes = {}) {
    let r;
    try { r = await fetch(url, opcoes); } catch { throw new Error("Não foi possível falar com o servidor."); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.erro || "Erro inesperado no servidor.");
    return j;
  }
  const postar = (url, corpo) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });

  // ---------- Carregar lista e painel ----------
  async function carregar(atualizar = false) {
    const botao = $("#btn-atualizar");
    botao.disabled = true;
    try {
      const j = await api("/api/inventario" + (atualizar ? "?atualizar=1" : ""));
      lista = j.colaboradores; catalogo = j.catalogo;
      const aviso = $("#aviso-m365");
      aviso.textContent = j.erro_m365 ? `Não foi possível buscar os colaboradores no Microsoft 365: ${j.erro_m365} Mostrando só quem já tem cadastro aqui.` : "";
      aviso.classList.toggle("visivel", !!j.erro_m365);
      desenharKpis(j.painel.kpis);
      desenharAnalises(j.painel);
      desenharPainel(j.painel);
      montarSetores();
      desenharTabela();
    } catch (e) {
      $("#corpo-tabela").innerHTML = `<tr><td colspan="12" class="carregando-linha">${esc(e.message)}</td></tr>`;
    } finally {
      botao.disabled = false;
    }
  }
  $("#btn-atualizar").addEventListener("click", () => carregar(true));

  function desenharKpis(k) {
    for (const [id, v] of Object.entries(k)) { const el = $("#k-" + id); if (el) el.textContent = v ?? "–"; }
    $("#k-itens").textContent = `${k.itens} itens no total`;
    $("#k-culpa_12m").textContent = k.trocas_12m ? `${k.culpa_12m} por responsabilidade` : "";
    $("#k-pendentes").closest(".kpi").classList.toggle("zerado", !k.pendentes);
    $("#k-atencao").closest(".kpi").classList.toggle("zerado", !k.atencao);
  }
  $$(".kpi[data-filtro]").forEach(b => b.addEventListener("click", () => {
    $("#filtro-situacao").value = b.dataset.filtro;
    trocarAba("lista");
    desenharTabela();
    $("#aba-lista").scrollIntoView({ behavior: "smooth", block: "start" });
  }));

  // ---------- Tabela ----------
  const temPendente = c => c.pendencias.some(p => p.nivel === "pendente");
  const FILTROS = {
    todos: c => c.situacao !== "ignorado",
    pendentes: c => temPendente(c),
    atencao: c => c.pendencias.length && !temPendente(c),
    em_dia: c => c.situacao === "normal" && c.total && !c.pendencias.length,
    com_itens: c => c.total > 0,
    sem_ativos: c => c.situacao === "sem_ativos" || c.situacao === "equipamento_proprio",
    equipamento_proprio: c => c.situacao === "equipamento_proprio",
    fora_m365: c => c.fora_m365,
    ocultos: c => c.situacao === "ignorado",
  };
  const semAcento = s => (s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

  function montarSetores() {
    const sel = $("#filtro-setor"), atualSetor = sel.value;
    const setores = [...new Set(lista.map(c => c.setor).filter(Boolean))].sort((a, b) => a.localeCompare(b, "pt-BR"));
    sel.length = 1;
    setores.forEach(s => sel.add(new Option(s, s)));
    sel.value = setores.includes(atualSetor) ? atualSetor : "";
  }

  function situacaoSelo(c) {
    if (c.situacao === "ignorado") return `<span class="selo-st st-cinza">Oculto</span>`;
    if (temPendente(c)) return `<span class="selo-st st-pendente" title="${esc(c.pendencias.map(p => p.texto).join("\n"))}">Pendente</span>`;
    if (c.pendencias.length) return `<span class="selo-st st-atencao" title="${esc(c.pendencias.map(p => p.texto).join("\n"))}">Revisar termo</span>`;
    if (c.situacao === "sem_ativos") return `<span class="selo-st st-cinza">Não usa ativos</span>`;
    if (c.situacao === "equipamento_proprio") return `<span class="selo-st st-cinza" title="Colaborador PJ: usa equipamento próprio (pessoal)">PJ · equip. próprio</span>`;
    return `<span class="selo-st st-ok">Em dia</span>`;
  }

  function desenharTabela() {
    $("#cab-tabela").innerHTML = `<th>Colaborador</th>${COLUNAS.map(([n]) => `<th class="num">${n}</th>`).join("")}` +
      `<th class="num">Outros</th><th>Termo</th><th class="num">Nota</th><th>Situação</th><th></th>`;
    const f = FILTROS[$("#filtro-situacao").value] || FILTROS.todos, setor = $("#filtro-setor").value;
    const termos = semAcento($("#filtro-texto").value).split(/\s+/).filter(Boolean);
    const filtrados = lista.filter(c => f(c) && (!setor || c.setor === setor) &&
      termos.every(t => semAcento(`${c.nome} ${c.email} ${c.setor} ${c.cargo} ${c.busca || ""}`).includes(t)));
    $("#contagem").textContent = `${filtrados.length} de ${lista.filter(FILTROS.todos).length} colaboradores`;
    if (!filtrados.length) {
      $("#corpo-tabela").innerHTML = `<tr><td colspan="12" class="carregando-linha">Ninguém encontrado com esses filtros.</td></tr>`;
      return;
    }
    $("#corpo-tabela").innerHTML = filtrados.map(c => {
      const usados = new Set(COLUNAS.flatMap(([, t]) => t));
      const cols = COLUNAS.map(([, tipos]) => tipos.reduce((s, t) => s + (c.contagem[t] || 0), 0));
      const outros = Object.entries(c.contagem).filter(([t]) => !usados.has(t)).reduce((s, [, q]) => s + q, 0);
      const termo = c.termo ? `<span class="hint">${esc(c.termo.gerado_em_br)}</span><br><small class="${c.termo.status === "Assinado" ? "status-ok" : "status-sim"}"
                                 ${c.termo.externo ? `title="Termo assinado fora do sistema e anexado"` : ""}>${esc(c.termo.status)}${c.termo.externo ? " (anexo)" : ""}</small>`
                            : (c.total ? `<small class="status-erro">Sem termo</small>` : `<span class="hint">—</span>`);
      return `<tr data-id="${esc(c.id)}" class="${temPendente(c) ? "linha-pend" : ""}">
        <td><button type="button" class="link-colab" data-abrir>${esc(c.nome || c.email)}</button>
          ${c.fora_m365 ? `<span class="selo-st st-pendente selo-mini" title="Conta desativada ou removida do Microsoft 365">Fora do M365</span>` : ""}
          <small class="hint bloco">${esc([c.setor, c.email].filter(Boolean).join(" · "))}</small></td>
        ${cols.map(n => `<td class="num">${n ? `<b>${n}</b>` : `<span class="zero">·</span>`}</td>`).join("")}
        <td class="num">${outros ? `<b>${outros}</b>` : `<span class="zero">·</span>`}</td>
        <td>${termo}</td>
        <td class="num"><span class="nota-chip nota-${c.classe}" title="${esc(c.faixa)} · ${c.trocas} troca(s)">${virgula(c.nota)}</span></td>
        <td>${situacaoSelo(c)}</td>
        <td class="num"><button type="button" class="btn-mais" data-incluir title="Incluir item para ${esc(c.nome)}">+</button></td></tr>`;
    }).join("");
  }
  $("#filtro-texto").addEventListener("input", desenharTabela);
  $("#filtro-situacao").addEventListener("change", desenharTabela);
  $("#filtro-setor").addEventListener("change", desenharTabela);
  $("#corpo-tabela").addEventListener("click", async e => {
    const tr = e.target.closest("tr[data-id]");
    if (!tr) return;
    if (e.target.closest("[data-incluir]")) { await abrirGaveta(tr.dataset.id); return abrirItem(); }
    abrirGaveta(tr.dataset.id);
  });

  // ---------- Abas ----------
  function trocarAba(aba) {
    $$(".aba").forEach(b => { const sim = b.dataset.aba === aba; b.classList.toggle("ativa", sim); b.setAttribute("aria-selected", sim); });
    $("#aba-lista").hidden = aba !== "lista";
    $("#aba-analises").hidden = aba !== "analises";
    $("#aba-painel").hidden = aba !== "painel";
  }
  $$(".aba").forEach(b => b.addEventListener("click", () => trocarAba(b.dataset.aba)));

  // ---------- Análises ----------
  function barras(el, pares, classe = () => "") {
    if (!pares.length) { el.innerHTML = `<p class="hint">Sem dados ainda.</p>`; return; }
    const max = Math.max(...pares.map(p => p[1]));
    el.innerHTML = pares.map(p => `<div class="barra"><span class="barra-r" title="${esc(p[0])}">${esc(p[0])}</span>
      <span class="barra-trilho"><span class="barra-v ${classe(p)}" style="width:${Math.max(3, p[1] / max * 100)}%"></span></span>
      <b class="barra-n">${p[1]}</b></div>`).join("");
  }
  function desenharAnalises(p) {
    barras($("#g-tipo"), p.por_tipo, ([t]) => ATIVOS.has(t) ? "" : "b-acess");
    barras($("#g-motivos"), p.motivos, m => "b-" + m[2]);
    barras($("#g-tipos-troca"), p.tipos_troca);
    barras($("#g-idade"), p.idade.filter(x => x[1]), ([f]) => f === "Mais de 5 anos" ? "b-colaborador" : f === "3 a 5 anos" ? "b-atencao" : f === "Sem data" ? "b-cinza" : "");
    barras($("#g-modelos"), p.modelos);
    barras($("#g-setor"), p.por_setor);
    $("#g-notas").innerHTML = p.menores_notas.length ? `<table class="notas-tab"><tbody>${p.menores_notas.map(n =>
      `<tr data-id="${esc(n.id)}"><td><button type="button" class="link-colab" data-abrir>${esc(n.nome)}</button></td>
       <td class="num">${n.trocas} troca(s)</td><td class="num"><span class="nota-chip nota-${n.classe}">${virgula(n.nota)}</span></td></tr>`).join("")}</tbody></table>`
      : `<p class="hint">Nenhuma troca registrada ainda.</p>`;
  }
  $("#g-notas").addEventListener("click", e => { const tr = e.target.closest("tr[data-id]"); if (tr) abrirGaveta(tr.dataset.id); });

  // ---------- Painel (apresentação) ----------
  // Cores: status (verde/amarelo/vermelho/cinza) sempre com ícone + texto; séries com paleta validada para daltonismo.
  const STATUS = {
    em_dia: { rotulo: "Em dia", icone: "✓", cor: "var(--ap-ok)", filtro: "em_dia" },
    atencao: { rotulo: "Revisar termo", icone: "!", cor: "var(--ap-atencao)", filtro: "atencao" },
    pendente: { rotulo: "Pendente", icone: "✕", cor: "var(--ap-pendente)", filtro: "pendentes" },
    sem_ativos: { rotulo: "Não usa ativos", icone: "–", cor: "var(--ap-neutro)", filtro: "sem_ativos" },
  };
  const ASSINATURA = { "Assinado": ["✓", "var(--ap-ok)"], "Aguardando": ["⏳", "var(--ap-atencao)"],
                       "Não enviado/falhou": ["!", "var(--ap-laranja)"], "Sem termo": ["✕", "var(--ap-pendente)"] };
  const SERIE = { entrega: "var(--ap-s1)", devolucao: "var(--ap-s2)", colaborador: "var(--ap-s3)", ciclo: "var(--ap-s1)", empresa: "var(--ap-s2)" };
  const FAIXA_COR = { otimo: "var(--ap-ok)", bom: "var(--ap-s1)", atencao: "var(--ap-atencao)", critico: "var(--ap-pendente)" };
  const pct = (n, t) => t ? Math.round(n / t * 100) : 0;
  const plural = (n, um, varios) => `${n} ${n === 1 ? um : varios}`;
  const vazio = txt => `<p class="ap-vazio">${esc(txt)}</p>`;

  // Barra empilhada 100% + legenda com número e %. segs: [{rotulo, n, cor, icone, filtro?}]
  function empilhada(segs, { legenda = true, alto = false } = {}) {
    const total = segs.reduce((s, x) => s + x.n, 0);
    if (!total) return vazio("Sem dados ainda.");
    const barra = `<div class="ap-pilha${alto ? " ap-pilha-alta" : ""}">${segs.filter(s => s.n).map(s => {
      const p = pct(s.n, total);
      return `<span class="ap-seg${s.filtro ? " ap-clicavel" : ""}" style="flex:${s.n};background:${s.cor}"
        data-dica="${esc(`${s.rotulo}: ${s.n} (${p}%)`)}" ${s.filtro ? `data-filtro="${s.filtro}"` : ""}>${alto && p >= 8 ? `${p}%` : ""}</span>`;
    }).join("")}</div>`;
    const leg = legenda ? `<ul class="ap-legenda">${segs.map(s => `<li${s.filtro ? ` class="ap-clicavel" data-filtro="${s.filtro}"` : ""}>
      <span class="ap-marca" style="background:${s.cor}">${s.icone || ""}</span>${esc(s.rotulo)}
      <b>${s.n}</b><small>${pct(s.n, total)}%</small></li>`).join("")}</ul>` : "";
    return barra + leg;
  }

  // Barras horizontais com valor no fim. pares: [[rotulo, n, cor?]]
  function horizontais(pares, corPadrao = "var(--ap-s1)") {
    if (!pares.length || !pares.some(p => p[1])) return vazio("Nada por aqui. 🎉");
    const max = Math.max(...pares.map(p => p[1]));
    return `<div class="ap-hbarras">${pares.map(([r, n, cor]) => `<div class="ap-hbarra" data-dica="${esc(`${r}: ${n}`)}">
      <span class="ap-hr">${esc(r)}</span>
      <span class="ap-htrilho"><span style="width:${n ? Math.max(2, n / max * 100) : 0}%;background:${cor || corPadrao}"></span></span>
      <b>${n}</b></div>`).join("")}</div>`;
  }

  // Colunas empilhadas por mês. series: [{rotulo, cor, valores[12]}]
  function colunas(meses, series, unidade) {
    const totais = meses.map((_, i) => series.reduce((s, x) => s + x.valores[i], 0));
    const soma = totais.reduce((a, b) => a + b, 0);
    if (!soma) return vazio(`Nenhum registro de ${unidade} nos últimos 12 meses.`);
    const max = Math.max(...totais), topo = Math.max(1, Math.ceil(max / (max > 4 ? 4 : 1)) * (max > 4 ? 4 : 1));
    const leg = `<ul class="ap-legenda ap-legenda-linha">${series.map(s =>
      `<li><span class="ap-marca" style="background:${s.cor}"></span>${esc(s.rotulo)} <b>${s.valores.reduce((a, b) => a + b, 0)}</b></li>`).join("")}</ul>`;
    const cols = meses.map((m, i) => {
      const dica = `${m}: ${plural(totais[i], unidade.replace(/s$/, ""), unidade)}` +
        series.filter(s => s.valores[i]).map(s => ` · ${s.rotulo} ${s.valores[i]}`).join("");
      return `<div class="ap-col" data-dica="${esc(dica)}">
        <span class="ap-col-n">${totais[i] || ""}</span>
        <div class="ap-col-pilha" style="height:${totais[i] / topo * 100}%">${series.filter(s => s.valores[i]).map(s =>
          `<span style="flex:${s.valores[i]};background:${s.cor}"></span>`).join("")}</div>
        <span class="ap-col-r">${esc(m)}</span></div>`;
    }).join("");
    return leg + `<div class="ap-col-area"><span class="ap-eixo ap-eixo-topo">${topo}</span><span class="ap-eixo ap-eixo-meio">${topo / 2 % 1 ? "" : topo / 2}</span>${cols}</div>`;
  }

  function desenharPainel(p) {
    const a = p.apresentacao, k = p.kpis, s = a.situacoes;
    const comItens = s.em_dia + s.atencao + s.pendente;
    $("#ap-atualizado").textContent = `Dados de ${a.atualizado} · ${plural(k.colaboradores, "colaborador", "colaboradores")} no Microsoft 365`;
    $("#ap-pct").textContent = a.pct_em_dia == null ? "–" : `${a.pct_em_dia}%`;
    $("#ap-pct").className = a.pct_em_dia >= 80 ? "ap-bom" : a.pct_em_dia >= 50 ? "ap-medio" : "ap-ruim";
    $("#ap-frase").innerHTML = comItens
      ? `<b>${s.em_dia}</b> de <b>${comItens}</b> colaboradores estão com cadastro e termo de entrega em dia (quem não usa ativos da empresa fica de fora da conta).
         ${s.atencao ? `<b>${s.atencao}</b> só precisa${s.atencao > 1 ? "m" : ""} revisar o termo` : ""}${s.atencao && s.pendente ? " e " : ""}${s.pendente ? `<b>${s.pendente}</b> ainda ${s.pendente > 1 ? "têm" : "tem"} pendência` : ""}${s.atencao || s.pendente ? "." : " Nenhuma pendência em aberto. 🎉"}`
      : "Ainda não há itens cadastrados.";

    const termosAno = a.termos_mes.entrega.reduce((x, y) => x + y, 0) + a.termos_mes.devolucao.reduce((x, y) => x + y, 0);
    const tiles = [
      ["👥", k.colaboradores, "Colaboradores", `${k.com_itens} com itens`],
      ["💻", k.ativos, "Ativos em uso", `${k.itens} itens contando acessórios`],
      ["📄", termosAno, "Termos em 12 meses", `${a.termos_mes.devolucao.reduce((x, y) => x + y, 0)} de devolução`],
      ["🔁", k.trocas_12m, "Trocas em 12 meses", k.trocas_12m ? `${k.culpa_12m} por responsabilidade do colaborador` : "nenhuma troca"],
      ["⭐", k.nota_media == null ? "10" : virgula(k.nota_media), "Nota média de cuidado", k.nota_media == null ? "ninguém perdeu pontos" : "entre quem teve trocas"],
      ["⚠️", k.sem_termo, "Sem termo de entrega", "têm itens e nenhum termo"],
    ];
    $("#ap-tiles").innerHTML = tiles.map(([ic, n, r, sub]) =>
      `<div class="ap-tile"><span class="ap-tile-ic" aria-hidden="true">${ic}</span><span class="ap-tile-n">${n}</span>
        <span class="ap-tile-r">${r}</span><small>${esc(sub)}</small></div>`).join("");

    $("#ap-situacao").innerHTML = empilhada(Object.entries(STATUS).map(([id, st]) =>
      ({ rotulo: st.rotulo, n: s[id], cor: st.cor, icone: st.icone, filtro: st.filtro })), { alto: true }) +
      `<p class="hint">Clique em uma faixa para ver quem está nela.</p>`;
    $("#ap-assinatura").innerHTML = empilhada(a.assinatura.map(([r, n]) =>
      ({ rotulo: r, n, cor: ASSINATURA[r][1], icone: ASSINATURA[r][0] })), { alto: true });
    $("#ap-pendencias").innerHTML = horizontais(a.pendencias, "var(--ap-pendente)");
    $("#ap-termos-mes").innerHTML = colunas(a.meses, [
      { rotulo: "Entrega", cor: SERIE.entrega, valores: a.termos_mes.entrega },
      { rotulo: "Devolução", cor: SERIE.devolucao, valores: a.termos_mes.devolucao }], "termos");
    $("#ap-trocas-mes").innerHTML = colunas(a.meses, a.grupos.map(([g, r]) =>
      ({ rotulo: r, cor: SERIE[g], valores: a.trocas_mes[g] })), "trocas");
    $("#ap-notas").innerHTML = horizontais(a.faixas.map(([r, n, cl]) => [r, n, FAIXA_COR[cl]]));
    const corIdade = { "Até 1 ano": "var(--ap-s1)", "1 a 3 anos": "var(--ap-s1)", "3 a 5 anos": "var(--ap-atencao)",
                       "Mais de 5 anos": "var(--ap-pendente)", "Sem data": "var(--ap-neutro)" };
    $("#ap-idade").innerHTML = horizontais(p.idade.map(([r, n]) => [r, n, corIdade[r]])) +
      `<p class="hint">Amarelo e vermelho: perto ou além da vida útil (planejar renovação).</p>`;
    $("#ap-setores").innerHTML = a.setores.length ? `<div class="ap-setores">${a.setores.map(([setor, v]) => {
      const t = v.em_dia + v.atencao + v.pendente;
      return `<div class="ap-setor"><span class="ap-setor-r" title="${esc(setor)}">${esc(setor)}</span>
        ${empilhada(["em_dia", "atencao", "pendente"].map(id => ({ rotulo: `${setor} · ${STATUS[id].rotulo}`, n: v[id], cor: STATUS[id].cor })), { legenda: false })}
        <span class="ap-setor-n"><b>${pct(v.em_dia, t)}%</b> em dia <small>(${t})</small></span></div>`;
    }).join("")}</div><ul class="ap-legenda ap-legenda-linha">${["em_dia", "atencao", "pendente"].map(id =>
      `<li><span class="ap-marca" style="background:${STATUS[id].cor}">${STATUS[id].icone}</span>${STATUS[id].rotulo}</li>`).join("")}</ul>`
      : vazio("Sem itens cadastrados por setor ainda.");
  }

  // Dica flutuante (hover) e clique nas faixas de situação
  const dica = $("#ap-dica"), painelAp = $("#aba-painel");
  painelAp.addEventListener("mousemove", e => {
    const alvo = e.target.closest("[data-dica]");
    if (!alvo) { dica.hidden = true; return; }
    dica.textContent = alvo.dataset.dica; dica.hidden = false;
    const x = Math.min(e.clientX + 14, window.innerWidth - dica.offsetWidth - 8);
    dica.style.left = `${x}px`; dica.style.top = `${e.clientY + 16}px`;
  });
  painelAp.addEventListener("mouseleave", () => { dica.hidden = true; });
  painelAp.addEventListener("click", e => {
    const alvo = e.target.closest("[data-filtro]");
    if (!alvo) return;
    if (document.fullscreenElement) document.exitFullscreen();
    $("#filtro-situacao").value = alvo.dataset.filtro;
    trocarAba("lista"); desenharTabela();
    $("#aba-lista").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("#ap-tela-cheia").addEventListener("click", () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else painelAp.requestFullscreen?.().catch(() => {});
  });
  document.addEventListener("fullscreenchange", () => {
    $("#ap-tela-cheia").textContent = document.fullscreenElement ? "✕ Sair da apresentação" : "⛶ Modo apresentação";
  });
  $("#ap-imprimir").addEventListener("click", () => {
    document.body.classList.add("imprimindo-painel");
    window.print();
    document.body.classList.remove("imprimindo-painel");
  });

  // ---------- Painel do colaborador ----------
  const gaveta = $("#gaveta"), fundo = $("#gaveta-fundo");
  function fecharGaveta() {
    gaveta.hidden = true; fundo.hidden = true; atual = null;
    document.body.classList.remove("sem-rolagem");
    history.replaceState(null, "", location.pathname);
  }
  $("#g-fechar").addEventListener("click", fecharGaveta);
  fundo.addEventListener("click", fecharGaveta);
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !gaveta.hidden && !$("dialog[open]")) fecharGaveta(); });

  async function abrirGaveta(id) {
    gaveta.hidden = false; fundo.hidden = false;
    document.body.classList.add("sem-rolagem");
    $("#g-corpo").classList.add("carregando");
    history.replaceState(null, "", "#c=" + id);
    try {
      atual = await api(`/api/inventario/${encodeURIComponent(id)}`);
      desenharGaveta();
    } catch (e) {
      $("#g-nome").textContent = "Não foi possível abrir";
      $("#g-sub").textContent = e.message;
    } finally {
      $("#g-corpo").classList.remove("carregando");
    }
  }

  function desenharGaveta() {
    const { colaborador: c, itens, nota, pendencias } = atual;
    $("#g-avatar").textContent = (c.nome || c.email).split(/\s+/).filter(Boolean).slice(0, 2).map(p => p[0]).join("").toUpperCase();
    $("#g-nome").textContent = c.nome || c.email;
    $("#g-sub").innerHTML = esc([c.email, c.setor, c.cargo].filter(Boolean).join(" · ")) +
      (c.fora_m365 ? ` <span class="selo-st st-pendente selo-mini">Fora do M365</span>` : "");
    const anel = $("#g-nota");
    anel.style.setProperty("--p", nota.nota * 10);
    anel.className = "nota-anel nota-" + nota.classe;
    anel.innerHTML = `<span>${virgula(nota.nota)}</span>`;
    $("#g-nota-faixa").textContent = `Nota de cuidado: ${nota.faixa}`;
    $("#g-nota-detalhe").innerHTML = nota.detalhes.length
      ? nota.detalhes.map(d => `<span class="${d.startsWith("+") ? "det-mais" : ""}">${esc(d)}</span>`).join("<br>")
      : "Nenhuma troca por responsabilidade do colaborador nos últimos 24 meses.";
    $("#g-pendencias").innerHTML = pendencias.length
      ? `<ul>${pendencias.map(p => `<li class="pend-${p.nivel}">${p.nivel === "pendente" ? "⚠️" : "🕓"} ${esc(p.texto)}</li>`).join("")}</ul>` +
        (pendencias.some(p => /termo/i.test(p.texto)) && itens.length ? `<p class="hint">Use “Gerar termo atualizado” para emitir o termo com os itens abaixo.</p>` : "")
      : (c.situacao === "ignorado" ? "" : `<p class="pend-ok">✓ Cadastro em dia</p>`);
    $("#g-pendencias").className = "pendencias " + (pendencias.some(p => p.nivel === "pendente") ? "tem-pend" : pendencias.length ? "tem-atencao" : "sem-pend");

    const termo = $("#g-termo");
    termo.href = `/?inventario=${encodeURIComponent(c.id)}`;
    termo.classList.toggle("desativado", !itens.length);
    termo.title = itens.length ? "Abre o formulário do termo já preenchido com os dados do M365 e os itens em posse" : "Inclua os itens em posse primeiro";

    $("#g-qtd").textContent = itens.length ? `(${itens.length})` : "";
    $("#g-itens").innerHTML = itens.length ? itens.map(i => `
      <div class="item-card ${i.categoria === "ativo" ? "" : "item-acess"}" data-item="${esc(i.id)}">
        <div class="item-ico" aria-hidden="true">${ICONES[i.tipo] || "📦"}</div>
        <div class="item-txt">
          <b>${esc(i.nome)}${i.quantidade > 1 ? ` × ${i.quantidade}` : ""}</b> ${i.marca_modelo ? `<span>${esc(i.marca_modelo)}</span>` : ""}
          <small>${i.patrimonio ? `Patr./série <b>${esc(i.patrimonio)}</b>` : "Sem patrimônio"}
            · ${esc(i.estado)}${i.desde ? ` · desde ${brData(i.desde)}` : ""}</small>
          ${i.config && Object.keys(i.config).length ? `<small class="item-config">⚙️ ${Object.entries(i.config).map(([k, v]) =>
              `${esc((UPGRADES[k] || {}).rotulo || k)}: <b>${esc(v)}</b>`).join(" · ")}</small>` : ""}
          ${i.obs ? `<small>${esc(i.obs)}</small>` : ""}
          <small class="hint">Cadastrado por ${esc(i.registrado_por)} em ${esc(i.registrado_em_br)}</small>
        </div>
        <div class="item-acoes">
          <button type="button" data-acao="editar">Corrigir</button>
          <button type="button" data-acao="trocar">Trocar</button>
          ${podeUpgrade(i) ? `<button type="button" data-acao="upgrade">Upgrade</button>` : ""}
          <button type="button" data-acao="baixa">Dar baixa</button>
        </div>
      </div>`).join("")
      : `<div class="vazio-itens">${c.situacao === "sem_ativos" ? "Marcado como “não usa ativos da empresa”."
        : c.situacao === "equipamento_proprio" ? "Colaborador PJ: usa equipamento próprio (pessoal), sem ativos da empresa." : "Nenhum item informado. Inclua o que o colaborador tem em posse."}</div>`;
    $("#g-situacao").value = c.situacao;
    const pj = c.situacao === "equipamento_proprio", comItens = atual.itens.length > 0;
    $("#g-pj").checked = pj;
    $("#g-pj").disabled = comItens && !pj;
    $("#g-pj-box").hidden = c.situacao === "ignorado";
    $("#g-pj-ajuda").textContent = comItens && !pj
      ? "Tem itens da empresa em posse: dê baixa neles antes de marcar como PJ com equipamento próprio."
      : "Não recebe ativos da empresa: fica sem pendência de itens e de termo.";
    $("#g-n-trocas").textContent = atual.trocas.length ? `(${atual.trocas.length})` : "";
    $("#g-n-upgrades").textContent = atual.upgrades.length ? `(${atual.upgrades.length})` : "";
    const nBonus = atual.bonus.filter(b => !b.cancelado).length;
    $("#g-n-bonus").textContent = nBonus ? `(${nBonus})` : "";
    const nPilhas = atual.pilhas.filter(p => !p.cancelado).length;
    $("#g-n-pilhas").textContent = nPilhas ? `(${nPilhas})` : "";
    desenharHistorico($(".sub-aba.ativa").dataset.sub);
  }

  $("#g-itens").addEventListener("click", e => {
    const b = e.target.closest("[data-acao]");
    if (!b) return;
    const item = atual.itens.find(i => i.id === b.closest("[data-item]").dataset.item);
    ({ editar: () => abrirItem(item), trocar: () => abrirTroca(item), upgrade: () => abrirUpgrade(item),
       baixa: () => abrirBaixa(item) })[b.dataset.acao]();
  });
  $("#g-incluir").addEventListener("click", () => abrirItem());
  $("#g-termo").addEventListener("click", e => { if (e.currentTarget.classList.contains("desativado")) e.preventDefault(); });

  async function mudarSituacao(situacao) {
    const antes = atual.colaborador.situacao;
    try {
      await postar(`/api/inventario/${atual.colaborador.id}/situacao`, { situacao });
      await recarregarTudo();
    } catch (err) {
      $("#g-situacao").value = antes;
      $("#g-pj").checked = antes === "equipamento_proprio";
      $("#g-pendencias").insertAdjacentHTML("afterbegin", `<p class="pend-erro">${esc(err.message)}</p>`);
    }
  }
  $("#g-situacao").addEventListener("change", e => mudarSituacao(e.target.value));
  $("#g-pj").addEventListener("change", e => mudarSituacao(e.target.checked ? "equipamento_proprio" : "normal"));

  function desenharHistorico(sub) {
    $$(".sub-aba").forEach(b => b.classList.toggle("ativa", b.dataset.sub === sub));
    const alvo = $("#g-hist"), vazio = t => `<p class="hint">${t}</p>`;
    if (sub === "trocas") {
      alvo.innerHTML = atual.trocas.length ? `<ol class="linha-tempo">${atual.trocas.map(t => `
        <li class="lt-${esc(t.grupo)}"><div class="lt-topo"><b>${brData(t.data)}</b> · ${esc(t.tipo)}
          <span class="motivo-chip m-${esc(t.grupo)}">${esc(t.motivo_rotulo)}${t.peso ? ` · −${virgula(t.peso)}` : ""}</span></div>
          <div>${esc(t.antigo_txt)} <span class="seta">→</span> ${esc(t.novo_txt)}</div>
          <small>${esc(t.descricao)}</small><small class="hint">Registrado por ${esc(t.por)}</small></li>`).join("")}</ol>`
        : vazio("Nenhuma troca registrada.");
    } else if (sub === "bonus") {
      alvo.innerHTML = atual.bonus.length ? `<ol class="linha-tempo">${atual.bonus.map(b => `
        <li class="lt-bonus${b.cancelado ? " cancelado" : ""}"><div class="lt-topo"><b>${brData(b.data)}</b> · ${esc(b.rotulo)}
          <span class="motivo-chip m-bonus">${b.cancelado ? "Cancelado" : `+${virgula(b.pontos)}`}</span></div>
          <small>${esc(b.descricao)}</small><small class="hint">Registrado por ${esc(b.por)}</small>
          ${b.cancelado ? `<small>Cancelado por ${esc(b.cancelado.por)} — ${esc(b.cancelado.motivo)}</small>`
            : `<button type="button" class="link-acao" data-cancelar-bonus="${esc(b.id)}">Cancelar</button>`}</li>`).join("")}</ol>`
        : vazio("Nenhum ponto positivo registrado. Use “+ Ponto positivo” ao lado da nota.");
    } else if (sub === "upgrades") {
      alvo.innerHTML = atual.upgrades.length ? `<ol class="linha-tempo">${atual.upgrades.map(u => `
        <li class="lt-${esc(u.grupo)}"><div class="lt-topo"><b>${brData(u.data)}</b> · ${esc(u.rotulo)}
          <span class="motivo-chip m-${esc(u.grupo)}">${esc(u.motivo_rotulo)}</span></div>
          <div>${esc(u.texto)}</div>${u.novo ? "" : `<small>No ${esc(u.origem_txt)}</small>`}
          ${u.descricao ? `<small>${esc(u.descricao)}</small>` : ""}<small class="hint">Registrado por ${esc(u.por)}</small></li>`).join("")}</ol>`
        : vazio("Nenhum upgrade registrado.");
    } else if (sub === "pilhas") {
      const validas = atual.pilhas.filter(p => !p.cancelado);
      const soma = t => validas.filter(p => p.tipo === t).reduce((s, p) => s + p.quantidade, 0);
      const resumo = validas.length ? `<p class="hint">Total entregue: <b>${soma("AA")}</b> pilha(s) AA (normal) e
        <b>${soma("AAA")}</b> pilha(s) AAA (palito)${validas[0] ? ` · última troca em ${brData(validas[0].data)}` : ""}.</p>` : "";
      alvo.innerHTML = `<div class="pilhas-topo"><button type="button" class="btn btn-sec btn-peq" id="g-pilhas">🔋 Registrar troca de pilhas</button></div>
        ${resumo}` + (atual.pilhas.length ? `<ol class="linha-tempo">${atual.pilhas.map(p => `
        <li class="lt-pilha${p.cancelado ? " cancelado" : ""}"><div class="lt-topo"><b>${brData(p.data)}</b> · ${p.quantidade} × ${esc(p.rotulo)}
          <span class="motivo-chip m-pilha-${esc(p.tipo)}">${p.cancelado ? "Cancelado" : esc(p.tipo)}</span></div>
          ${p.equipamento ? `<div>${esc(p.equipamento)}</div>` : ""}
          ${p.obs ? `<small>${esc(p.obs)}</small>` : ""}<small class="hint">Registrado por ${esc(p.por)}</small>
          ${p.cancelado ? `<small>Cancelado por ${esc(p.cancelado.por)} — ${esc(p.cancelado.motivo)}</small>`
            : `<button type="button" class="link-acao" data-cancelar-pilha="${esc(p.id)}">Cancelar</button>`}</li>`).join("")}</ol>`
        : vazio("Nenhuma troca de pilhas registrada para este colaborador."));
    } else if (sub === "anteriores") {
      alvo.innerHTML = atual.baixados.length ? `<ul class="lista-hist">${atual.baixados.map(i => `
        <li><b>${esc(i.nome)}</b> ${esc(i.marca_modelo || "")}${i.patrimonio ? ` · patr. ${esc(i.patrimonio)}` : ""}
          <small>${esc(i.baixa_rotulo)} em ${esc(i.baixa_em_br)} por ${esc(i.baixa.por)}${i.baixa.obs ? ` — ${esc(i.baixa.obs)}` : ""}</small></li>`).join("")}</ul>`
        : vazio("Nenhum item saiu da posse deste colaborador.");
    } else if (sub === "eventos") {
      alvo.innerHTML = atual.eventos.length ? `<ul class="lista-hist">${atual.eventos.map(ev => `
        <li><small class="hint">${esc(ev.em_br)} · ${esc(ev.por)}</small>${esc(ev.texto)}</li>`).join("")}</ul>`
        : vazio("Nenhuma alteração registrada.");
    } else {
      // Numeração em ordem cronológica (Termo 1 é o mais antigo); a lista mostra o mais recente primeiro.
      const n = atual.termos.length, num = i => n - i;
      const titulo = t => `${t.tipo === "devolucao" ? "Devolução" : "Entrega"} · ${esc(t.gerado_em_br)}`;
      const link = (url, texto) => url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${texto}</a>` : `<b>${texto}</b>`;
      const assinatura = (t, i) => {
        const a = t.assinatura;
        if (a) return `<div class="termo-assinatura">✍️ ${link(a.url, `Assinatura ${num(i)}`)}
            <span class="selo-st st-ok selo-mini">Assinado fora do sistema em ${esc(a.data_br)}</span>
            <button type="button" class="link-acao" data-desconsiderar="${esc(a.id)}">Desconsiderar</button>
            <small>${esc(a.nome_original)} · anexado por ${esc(a.anexado_por)} em ${esc(a.anexado_em_br)}${a.obs ? ` — ${esc(a.obs)}` : ""}</small></div>`;
        if (t.status === "Assinado") return `<div class="termo-assinatura"><small>✍️ Assinado pela D4Sign</small></div>`;
        return `<div class="termo-assinatura sem-assinatura"><small>${esc(t.status)}</small>
            <button type="button" class="btn btn-sec btn-peq" data-anexar-assinatura="${esc(t.base)}"
              title="Assinado em papel ou em outra plataforma: anexe o arquivo e ele fica ligado a este termo">📎 Anexar assinatura</button></div>`;
      };
      const termos = atual.termos.map((t, i) => t.externo ? `
        <li><span class="termo-num">Termo ${num(i)}</span> ${link(t.url, titulo(t))}
          <span class="selo-st st-ok selo-mini">Assinado fora do sistema</span>
          <button type="button" class="link-acao" data-desconsiderar="${esc(t.id)}">Desconsiderar</button>
          <small>Termo e assinatura no mesmo arquivo: ${esc(t.nome_original)} · anexado por ${esc(t.anexado_por)} em ${esc(t.anexado_em_br)}${t.obs ? ` — ${esc(t.obs)}` : ""}</small></li>` : `
        <li><span class="termo-num">Termo ${num(i)}</span> ${link(t.url, titulo(t))}${assinatura(t, i)}</li>`);
      const deTermo = base => {
        const t = atual.termos.find(x => x.base === base);
        return t ? ` (assinatura do termo de ${t.tipo === "devolucao" ? "devolução" : "entrega"} de ${esc(t.gerado_em_br)})` : "";
      };
      const desconsiderados = atual.termos_desconsiderados.map(t => `
        <li class="termo-desconsiderado"><a href="${esc(t.url)}" target="_blank" rel="noopener">${esc(t.nome_original)}</a>${t.termo ? deTermo(t.termo) : ""}
          <small>Desconsiderado por ${esc(t.por)} em ${esc(t.em_br)} — ${esc(t.motivo)}</small></li>`);
      alvo.innerHTML = termos.length || desconsiderados.length
        ? `<ul class="lista-hist">${termos.join("")}${desconsiderados.join("")}</ul>`
        : vazio("Nenhum termo gerado ou anexado para este colaborador. Use “Anexar termo assinado” para os assinados fora do sistema.");
    }
  }
  $$(".sub-aba").forEach(b => b.addEventListener("click", () => desenharHistorico(b.dataset.sub)));
  $("#g-hist").addEventListener("click", e => {
    const d = e.target.closest("[data-desconsiderar]"), b = e.target.closest("[data-cancelar-bonus]");
    if (d) {
      const id = d.dataset.desconsiderar, t = atual.termos.find(t => t.id === id || (t.assinatura && t.assinatura.id === id));
      abrirDesconsiderar(t && t.assinatura && t.assinatura.id === id
        ? { id, tipo: t.tipo, gerado_em_br: t.assinatura.data_br, nome_original: t.assinatura.nome_original } : t);
    }
    const a = e.target.closest("[data-anexar-assinatura]");
    if (a) abrirAnexo(atual.termos.find(t => t.base === a.dataset.anexarAssinatura));
    if (b) abrirCancelarBonus(atual.bonus.find(x => x.id === b.dataset.cancelarBonus));
    const p = e.target.closest("[data-cancelar-pilha]");
    if (p) abrirCancelarPilhas(atual.pilhas.find(x => x.id === p.dataset.cancelarPilha));
    if (e.target.closest("#g-pilhas")) abrirPilhas();
  });

  async function recarregarTudo() {
    const id = atual.colaborador.id;
    await Promise.all([abrirGaveta(id), carregar()]);
  }

  // ---------- Campos de item (incluir, corrigir e item novo da troca) ----------
  let dl = 0;
  function montarCampos(alvo, item = {}, soCategoria = null) {
    alvo.innerHTML = "";
    alvo.appendChild($("#tpl-campos-item").content.cloneNode(true));
    const tipo = $("[name=tipo]", alvo), modelo = $("[name=marca_modelo]", alvo);
    const lista = document.createElement("datalist");
    lista.id = "dl-modelos-" + (++dl);
    alvo.appendChild(lista);
    modelo.setAttribute("list", lista.id);
    if (soCategoria) $$("optgroup", tipo).forEach(g => { g.disabled = (g.label === "Ativos") !== (soCategoria === "ativo"); });
    const aoTrocarTipo = () => {
      const t = tipo.value, acess = t && !ATIVOS.has(t);
      $(".so-outro", alvo).hidden = t !== "Outro";
      $$(".so-acess", alvo).forEach(el => { el.hidden = !acess; });
      $(".so-acess-campo", alvo).hidden = !acess;
      lista.innerHTML = (catalogo[t] || []).map(m => `<option value="${esc(m)}"></option>`).join("");
    };
    tipo.addEventListener("change", aoTrocarTipo);
    for (const k of ["tipo", "descricao", "marca_modelo", "patrimonio", "estado", "quantidade", "desde", "obs"])
      if (item[k] !== undefined && item[k] !== "") $(`[name=${k}]`, alvo).value = item[k];
    aoTrocarTipo();
  }
  function coletarCampos(alvo) {
    const v = n => $(`[name=${n}]`, alvo).value.trim();
    return { tipo: v("tipo"), descricao: v("descricao"), marca_modelo: v("marca_modelo"), patrimonio: v("patrimonio"),
             estado: v("estado"), quantidade: parseInt(v("quantidade"), 10) || 1, desde: v("desde"), obs: v("obs") };
  }

  // ---------- Diálogos ----------
  $$("dialog [data-fechar]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
  const erroDlg = (dlg, msg) => { const a = $("[data-erro]", dlg); a.textContent = msg || ""; a.classList.toggle("visivel", !!msg); };
  async function enviarDlg(dlg, acao) {
    const botao = $("button[type=submit]", dlg);
    botao.disabled = true;
    erroDlg(dlg, "");
    try { await acao(); dlg.close(); await recarregarTudo(); }
    catch (e) { erroDlg(dlg, e.message); }
    finally { botao.disabled = false; }
  }
  const descreverItem = i => `<span class="item-ico">${ICONES[i.tipo] || "📦"}</span><div><b>${esc(i.nome)}</b> ${esc(i.marca_modelo || "")}
    <small>${i.patrimonio ? `Patr./série ${esc(i.patrimonio)} · ` : ""}${esc(i.estado)}${i.desde ? ` · desde ${brData(i.desde)}` : ""}</small></div>`;

  let itemEditado = null;
  function abrirItem(item = null) {
    if (!atual) return;
    itemEditado = item;
    const dlg = $("#dlg-item");
    $("#dlg-item-titulo").textContent = item ? "Corrigir item" : "Incluir item em posse";
    $("#dlg-item-quem").textContent = item
      ? "Use para corrigir um cadastro errado. Se o equipamento foi substituído, use “Trocar”."
      : `Item que ${atual.colaborador.nome} tem em posse hoje.`;
    montarCampos($("#campos-item"), item || { estado: "Bom" });
    $("#item-estoque-box").hidden = !!item;
    $("#item-estoque").checked = true;
    erroDlg(dlg, "");
    dlg.showModal();
    $("[name=tipo]", dlg).focus();
  }
  $("#form-item").addEventListener("submit", e => {
    e.preventDefault();
    const dlg = $("#dlg-item"), campos = coletarCampos($("#campos-item")), id = atual.colaborador.id;
    enviarDlg(dlg, () => itemEditado ? postar(`/api/inventario/${id}/itens/${itemEditado.id}`, campos)
                                     : postar(`/api/inventario/${id}/itens`, { ...campos, usar_estoque: $("#item-estoque").checked }));
  });

  let itemTroca = null;
  function abrirTroca(item) {
    itemTroca = item;
    const dlg = $("#dlg-troca");
    $("#troca-atual").innerHTML = `<span class="hint">Sai da posse:</span>` + descreverItem(item);
    $$("[name=motivo]", dlg).forEach(r => { r.checked = false; });
    $("#troca-descricao").value = "";
    $("#troca-data").value = hojeIso();
    $("#troca-data").max = hojeIso();
    $("#troca-destino").value = "nenhum";
    montarCampos($("#campos-novo"), { tipo: item.tipo, descricao: item.descricao, quantidade: item.quantidade }, item.categoria);
    impactoTroca();
    erroDlg(dlg, "");
    dlg.showModal();
  }
  function impactoTroca() {
    const r = $("[name=motivo]:checked", $("#dlg-troca")), el = $("#troca-impacto");
    if (!r || !itemTroca) { el.textContent = ""; el.className = "impacto"; return; }
    const peso = +r.dataset.peso, { nota, perdidos, ganhos } = atual.nota;
    if (!peso) { el.textContent = `Não afeta a nota de cuidado (continua ${virgula(nota)}).`; el.className = "impacto impacto-ok"; return; }
    const umAno = new Date(Date.now() - 365 * 864e5).toISOString().slice(0, 10);
    const reinc = atual.trocas.some(t => t.peso && t.tipo === itemTroca.tipo && t.data >= umAno) ? cfg.peso_reincidencia : 0;
    const nova = Math.min(10, Math.round((Math.max(0, 10 - perdidos - peso - reinc) + ganhos) * 10) / 10);
    const faixa = cfg.faixas.find(f => nova >= f[0]);
    el.textContent = `Nota de cuidado: ${virgula(nota)} → ${virgula(nova)} (${faixa[1]})` + (reinc ? ` — inclui −${virgula(reinc)} por reincidência em ${itemTroca.tipo}.` : ".");
    el.className = "impacto impacto-" + faixa[2];
  }
  $$("#dlg-troca [name=motivo]").forEach(r => r.addEventListener("change", impactoTroca));
  $("#form-troca").addEventListener("submit", e => {
    e.preventDefault();
    const dlg = $("#dlg-troca"), motivo = ($("[name=motivo]:checked", dlg) || {}).value;
    enviarDlg(dlg, () => postar(`/api/inventario/${atual.colaborador.id}/itens/${itemTroca.id}/troca`, {
      motivo, descricao: $("#troca-descricao").value, data: $("#troca-data").value, novo: coletarCampos($("#campos-novo")),
      destino_antigo: $("#troca-destino").value,
    }));
  });

  let itemBaixa = null;
  function abrirBaixa(item) {
    itemBaixa = item;
    const dlg = $("#dlg-baixa");
    $("#baixa-atual").innerHTML = descreverItem(item);
    $$("[name=baixa]", dlg).forEach(r => { r.checked = false; });
    $("#baixa-obs").value = "";
    $("#baixa-conservado").checked = false;
    $("#baixa-conservado-box").hidden = true;
    $("#baixa-destino-box").hidden = true;
    $("#baixa-destino").value = "estoque";
    erroDlg(dlg, "");
    dlg.showModal();
  }
  $$("#dlg-baixa [name=baixa]").forEach(r => r.addEventListener("change", () => {
    $("#baixa-conservado-box").hidden = r.value !== "devolvido";
    $("#baixa-destino-box").hidden = r.value !== "devolvido";
  }));
  $("#form-baixa").addEventListener("submit", e => {
    e.preventDefault();
    const dlg = $("#dlg-baixa"), motivo = ($("[name=baixa]:checked", dlg) || {}).value;
    enviarDlg(dlg, () => postar(`/api/inventario/${atual.colaborador.id}/itens/${itemBaixa.id}/baixa`,
                                { motivo, obs: $("#baixa-obs").value, conservado: motivo === "devolvido" && $("#baixa-conservado").checked,
                                  destino: motivo === "devolvido" ? $("#baixa-destino").value : "nenhum" }));
  });

  // ---------- Pontos positivos (fazem a nota subir) ----------
  const dlgBonus = $("#dlg-bonus");
  $("#g-bonus").addEventListener("click", () => {
    $$("[name=bonus]", dlgBonus).forEach(r => { r.checked = false; });
    $("#bonus-descricao").value = "";
    $("#bonus-data").value = hojeIso();
    $("#bonus-data").max = hojeIso();
    impactoBonus();
    erroDlg(dlgBonus, "");
    dlgBonus.showModal();
  });
  function impactoBonus() {
    const r = $("[name=bonus]:checked", dlgBonus), el = $("#bonus-impacto"), { nota } = atual.nota;
    if (!r) { el.textContent = ""; el.className = "impacto"; return; }
    const nova = Math.min(10, Math.round((nota + +r.dataset.pontos) * 10) / 10);
    const faixa = cfg.faixas.find(f => nova >= f[0]);
    el.textContent = nota >= 10 ? "A nota já está no máximo (10). O ponto positivo fica registrado no histórico."
      : `Nota de cuidado: ${virgula(nota)} → ${virgula(nova)} (${faixa[1]}), se ainda estiver dentro do limite por ano.`;
    el.className = "impacto impacto-" + (nota >= 10 ? "ok" : faixa[2]);
  }
  $$("[name=bonus]", dlgBonus).forEach(r => r.addEventListener("change", impactoBonus));
  $("#form-bonus").addEventListener("submit", e => {
    e.preventDefault();
    enviarDlg(dlgBonus, async () => {
      await postar(`/api/inventario/${atual.colaborador.id}/bonus`, {
        motivo: ($("[name=bonus]:checked", dlgBonus) || {}).value, descricao: $("#bonus-descricao").value, data: $("#bonus-data").value });
      $$(".sub-aba").forEach(b => b.classList.toggle("ativa", b.dataset.sub === "bonus"));
    });
  });

  // ---------- Troca de pilhas (só histórico, não afeta a nota) ----------
  const dlgPilhas = $("#dlg-pilhas"), USAM_PILHA = new Set(cfg.usam_pilha || []);
  const textoEquip = i => [i.nome, i.marca_modelo].filter(Boolean).join(" ") + (i.patrimonio ? ` (patr. ${i.patrimonio})` : "");
  function abrirPilhas() {
    if (!atual) return;
    $("#pilhas-quem").textContent = atual.colaborador.nome;
    $$("[name=tipo_pilha]", dlgPilhas).forEach(r => { r.checked = false; });
    $("#pilhas-qtd").value = 2;
    $("#pilhas-data").value = hojeIso();
    $("#pilhas-data").max = hojeIso();
    const itens = [...atual.itens].sort((a, b) => USAM_PILHA.has(b.tipo) - USAM_PILHA.has(a.tipo));
    const sugerido = itens.find(i => USAM_PILHA.has(i.tipo));
    $("#pilhas-equip").innerHTML = `<option value="">Não informar</option>` +
      itens.map(i => `<option${i === sugerido ? " selected" : ""}>${esc(textoEquip(i))}</option>`).join("") +
      `<option value="__outro">Outro equipamento…</option>`;
    $("#pilhas-equip-outro").value = "";
    $("#pilhas-obs").value = "";
    aoEscolherEquip();
    erroDlg(dlgPilhas, "");
    dlgPilhas.showModal();
  }
  function aoEscolherEquip() { $(".pilhas-outro", dlgPilhas).hidden = $("#pilhas-equip").value !== "__outro"; }
  $("#pilhas-equip").addEventListener("change", aoEscolherEquip);
  $("#form-pilhas").addEventListener("submit", e => {
    e.preventDefault();
    const sel = $("#pilhas-equip").value;
    enviarDlg(dlgPilhas, async () => {
      await postar(`/api/inventario/${atual.colaborador.id}/pilhas`, {
        tipo: ($("[name=tipo_pilha]:checked", dlgPilhas) || {}).value, quantidade: $("#pilhas-qtd").value.trim(),
        data: $("#pilhas-data").value, obs: $("#pilhas-obs").value,
        equipamento: sel === "__outro" ? $("#pilhas-equip-outro").value : sel });
      $$(".sub-aba").forEach(b => b.classList.toggle("ativa", b.dataset.sub === "pilhas"));
    });
  });

  // ---------- Upgrade ----------
  const dlgUp = $("#dlg-upgrade");
  let itemUpgrade = null;
  function abrirUpgrade(item) {
    itemUpgrade = item;
    const computador = COMPUTADORES.has(item.tipo);
    $("#upgrade-atual").innerHTML = `<span class="hint">A partir de:</span>` + descreverItem(item);
    $$("[name=upgrade]", dlgUp).forEach(r => {
      const componente = !UPGRADES[r.value].tipo;
      r.checked = !computador && UPGRADES[r.value].tipo === item.tipo;  // periférico: já vem marcado o próprio tipo
      r.disabled = componente && !computador;
      r.closest("label").hidden = componente && !computador;
    });
    $("#upgrade-so-perif").hidden = computador;
    $$("[name=motivo_upgrade]", dlgUp).forEach(r => { r.checked = false; });
    $$(".up-bloco [data-c]", dlgUp).forEach(el => { el.value = ""; });
    $("#upgrade-descricao").value = "";
    $("#upgrade-data").value = hojeIso();
    $("#upgrade-data").max = hojeIso();
    aoEscolherUpgrade();
    erroDlg(dlgUp, "");
    dlgUp.showModal();
  }
  function aoEscolherUpgrade() {
    const k = ($("[name=upgrade]:checked", dlgUp) || {}).value, up = UPGRADES[k];
    const bloco = !up ? "" : up.tipo ? "periferico" : k;
    $$(".up-bloco", dlgUp).forEach(b => { b.hidden = b.dataset.up !== bloco; });
    $("#upgrade-escolha").hidden = !!up;
    $("#upgrade-o-que").textContent = up ? `· ${up.rotulo}` : "";
    if (!up || !up.tipo) return;
    const candidatos = atual.itens.filter(i => up.substitui.includes(i.tipo));
    $("#up-substitui").innerHTML = candidatos.length ? `
      <p class="hint">Marque o que o novo item substitui (sai da posse). Sem marcar, ele entra como item adicional.</p>
      <div class="up-subst">${candidatos.map(i => `<label><input type="checkbox" value="${esc(i.id)}"${i.id === itemUpgrade.id ? " checked" : ""}>
        ${ICONES[i.tipo] || "📦"} ${esc(i.nome)} ${esc(i.marca_modelo || "")}${i.patrimonio ? ` · patr. ${esc(i.patrimonio)}` : ""}</label>`).join("")}</div>` : "";
    montarCampos($("#campos-up-novo"), { tipo: up.tipo, estado: "Novo (Lacrado)" });
    $("#campos-up-novo [name=tipo]").disabled = true;
  }
  $$("[name=upgrade]", dlgUp).forEach(r => r.addEventListener("change", aoEscolherUpgrade));
  $("#form-upgrade").addEventListener("submit", e => {
    e.preventDefault();
    const k = ($("[name=upgrade]:checked", dlgUp) || {}).value, up = UPGRADES[k];
    const corpo = { upgrade: k, motivo: ($("[name=motivo_upgrade]:checked", dlgUp) || {}).value,
                    descricao: $("#upgrade-descricao").value, data: $("#upgrade-data").value };
    if (up && up.tipo) {
      corpo.novo = coletarCampos($("#campos-up-novo"));
      corpo.substitui = $$("#up-substitui input:checked").map(c => c.value);
    } else if (up) {
      corpo.componente = Object.fromEntries($$(`.up-bloco[data-up="${k}"] [data-c]`, dlgUp).map(el => [el.dataset.c, el.value.trim()]));
    }
    enviarDlg(dlgUp, () => postar(`/api/inventario/${atual.colaborador.id}/itens/${itemUpgrade.id}/upgrade`, corpo));
  });

  // ---------- Anexar termo assinado fora do sistema ----------
  // Sem termo: anexo avulso (termo feito fora do sistema). Com termo: assinatura daquele termo gerado aqui,
  // feita fora da D4Sign (papel, outra plataforma) — fica ligada a ele: Termo 1 -> Assinatura 1.
  const dlgAnexo = $("#dlg-anexar"), textoAnexo = $("#anexo-nome").textContent;
  let termoAnexo = null;
  $("#g-anexar").addEventListener("click", () => abrirAnexo(null));
  function abrirAnexo(termo) {
    termoAnexo = termo;
    const tipo = termo ? (termo.tipo === "devolucao" ? "devolução" : "entrega") : "";
    $("#anexo-titulo").textContent = termo ? "Anexar assinatura do termo" : "Anexar termo assinado";
    $("#anexo-explica").hidden = !!termo;
    $("#anexo-tipos").hidden = !!termo;
    $("#anexo-vinculo").hidden = !termo;
    $("#anexo-vinculo").innerHTML = termo ? `
      <p>📄 <b>Termo de ${tipo} gerado em ${esc(termo.gerado_em_br)}</b> <small class="hint">(${esc(termo.status)} na D4Sign)</small></p>
      <p class="hint">Escolha o arquivo assinado fora do sistema (papel escaneado ou outra plataforma). Ele fica ligado a este termo
        e o termo passa a valer como <b>assinado</b>, conferido pelos itens do próprio termo.</p>` : "";
    $("#anexo-arquivo").value = "";
    $("#anexo-nome").textContent = textoAnexo;
    $("#anexo-soltar").classList.remove("com-arquivo");
    $("[name=tipo_termo][value=entrega]", dlgAnexo).checked = true;
    $("#anexo-data").value = "";
    $("#anexo-data").max = hojeIso();
    $("#anexo-obs").value = "";
    if (termo) $("#anexo-data").min = termo.gerado_em.slice(0, 10);
    else $("#anexo-data").removeAttribute("min");
    itensAnexo();
    erroDlg(dlgAnexo, "");
    dlgAnexo.showModal();
  }
  function itensAnexo() {
    const entrega = $("[name=tipo_termo]:checked", dlgAnexo).value === "entrega", itens = atual.itens;
    $("#anexo-itens").innerHTML = termoAnexo || !entrega ? "" : itens.length ? `
      <p class="hint">Fica registrado que o termo cobre os ${itens.length} item(ns) em posse hoje:</p>
      <ul>${itens.map(i => `<li>${ICONES[i.tipo] || "📦"} ${esc(i.nome)}${i.quantidade > 1 ? ` × ${i.quantidade}` : ""} ${esc(i.marca_modelo || "")}
        ${i.patrimonio ? `· patr. ${esc(i.patrimonio)}` : ""}</li>`).join("")}</ul>
      <p class="hint">Se o termo assinado não tem exatamente esses itens, corrija a lista antes de anexar.</p>`
      : `<p class="pend-erro">Inclua primeiro os itens em posse: o termo de entrega anexado é conferido com eles.</p>`;
  }
  $$("[name=tipo_termo]", dlgAnexo).forEach(r => r.addEventListener("change", itensAnexo));
  $("#anexo-arquivo").addEventListener("change", e => {
    const f = e.target.files[0];
    $("#anexo-nome").textContent = f ? f.name : textoAnexo;
    $("#anexo-soltar").classList.toggle("com-arquivo", !!f);
  });
  $("#form-anexar").addEventListener("submit", e => {
    e.preventDefault();
    const f = $("#anexo-arquivo").files[0];
    enviarDlg(dlgAnexo, async () => {
      if (!f) throw new Error("Escolha o arquivo do termo assinado.");
      if (f.size > 15 * 1024 * 1024) throw new Error("Arquivo grande demais: envie até 15 MB.");
      const dados = new FormData();
      dados.append("arquivo", f);
      dados.append("tipo", $("[name=tipo_termo]:checked", dlgAnexo).value);
      dados.append("data", $("#anexo-data").value);
      dados.append("obs", $("#anexo-obs").value);
      if (termoAnexo) dados.append("termo", termoAnexo.base);
      await api(`/api/inventario/${atual.colaborador.id}/termos`, { method: "POST", body: dados });
      $$(".sub-aba").forEach(b => b.classList.toggle("ativa", b.dataset.sub === "termos"));
    });
  });

  // Diálogo "Por quê?" para desfazer sem apagar: desconsiderar termo anexado e cancelar ponto positivo.
  const dlgMotivo = $("#dlg-motivo");
  let urlMotivo = "";
  function pedirMotivo({ titulo, qual, aviso, botao, placeholder, url }) {
    urlMotivo = url;
    $("#motivo-titulo").textContent = titulo;
    $("#motivo-qual").textContent = qual;
    $("#motivo-aviso").textContent = aviso;
    $("#motivo-ok").textContent = botao;
    $("#motivo-texto").value = "";
    $("#motivo-texto").placeholder = placeholder;
    erroDlg(dlgMotivo, "");
    dlgMotivo.showModal();
  }
  $("#form-motivo").addEventListener("submit", e => {
    e.preventDefault();
    enviarDlg(dlgMotivo, () => postar(urlMotivo, { motivo: $("#motivo-texto").value }));
  });
  function abrirDesconsiderar(t) {
    if (!t) return;
    pedirMotivo({ titulo: "Desconsiderar termo anexado", botao: "Desconsiderar",
      qual: `${t.tipo === "devolucao" ? "Devolução" : "Entrega"} assinada em ${t.gerado_em_br} · ${t.nome_original}`,
      aviso: "O arquivo continua guardado no histórico, mas deixa de contar como termo assinado.",
      placeholder: "Ex.: arquivo de outro colaborador; termo incompleto…",
      url: `/api/inventario/${atual.colaborador.id}/anexos/${t.id}/desconsiderar` });
  }
  function abrirCancelarBonus(b) {
    if (!b) return;
    pedirMotivo({ titulo: "Cancelar ponto positivo", botao: "Cancelar ponto positivo",
      qual: `${b.rotulo} (+${virgula(b.pontos)}) de ${brData(b.data)}`,
      aviso: "Continua no histórico, mas deixa de contar na nota.",
      placeholder: "Ex.: lançado no colaborador errado…",
      url: `/api/inventario/${atual.colaborador.id}/bonus/${b.id}/cancelar` });
  }
  function abrirCancelarPilhas(p) {
    if (!p) return;
    pedirMotivo({ titulo: "Cancelar troca de pilhas", botao: "Cancelar registro",
      qual: `${p.quantidade} × ${p.rotulo} em ${brData(p.data)}${p.equipamento ? ` · ${p.equipamento}` : ""}`,
      aviso: "Continua no histórico, mas deixa de contar nos totais e na exportação.",
      placeholder: "Ex.: lançado no colaborador errado; quantidade errada…",
      url: `/api/inventario/${atual.colaborador.id}/pilhas/${p.id}/cancelar` });
  }

  // ---------- Modelos de ativos e acessórios (cadastro da lista de Marca/Modelo) ----------
  const dlgMod = $("#dlg-modelos");
  let cadastrados = [];
  async function carregarModelos() {
    const j = await api("/api/inventario/modelos");
    cadastrados = j.modelos; catalogo = j.catalogo;
    desenharModelos();
  }
  function desenharModelos() {
    const t = $("#mod-tipo").value, alvo = $("#mod-lista");
    const chip = m => `<li title="Cadastrado por ${esc(m.por)} em ${brData(m.em)}">${esc(m.modelo)}
      <button type="button" data-remover="${esc(m.id)}" title="Tirar da lista" aria-label="Tirar ${esc(m.modelo)} da lista">×</button></li>`;
    if (!t) {
      const tipos = [...new Set(cadastrados.map(m => m.tipo))].sort();
      alvo.innerHTML = tipos.length
        ? `<p class="hint">Modelos cadastrados aqui (escolha um tipo para ver a lista completa):</p>` +
          tipos.map(tp => `<h3>${esc(tp)}</h3><ul>${cadastrados.filter(m => m.tipo === tp).map(chip).join("")}</ul>`).join("")
        : `<p class="vazio">Nenhum modelo cadastrado ainda. Escolha o tipo e informe a marca e o modelo.</p>`;
      return;
    }
    const meus = cadastrados.filter(m => m.tipo === t), nomes = new Set(meus.map(m => semAcento(m.modelo)));
    const outros = (catalogo[t] || []).filter(m => !nomes.has(semAcento(m)));
    alvo.innerHTML = `<h3>${esc(t)}: cadastrados aqui</h3>` +
      (meus.length ? `<ul>${meus.map(chip).join("")}</ul>` : `<p class="vazio">Nenhum ainda.</p>`) +
      (outros.length ? `<h3>Já na lista (padrão do sistema ou usados em termos/inventário)</h3>
        <ul>${outros.map(m => `<li class="fixo">${esc(m)}</li>`).join("")}</ul>` : "");
  }
  $("#btn-modelos").addEventListener("click", async () => {
    erroDlg(dlgMod, ""); $("#mod-nome").value = ""; $("#mod-salvo").textContent = "";
    dlgMod.showModal();
    try { await carregarModelos(); } catch (e) { erroDlg(dlgMod, e.message); }
  });
  $("#mod-tipo").addEventListener("change", () => { erroDlg(dlgMod, ""); desenharModelos(); });
  async function incluirModelo() {
    const botao = $("#mod-incluir"), tipo = $("#mod-tipo").value, modelo = $("#mod-nome").value.trim();
    if (!tipo) return erroDlg(dlgMod, "Escolha o tipo.");
    if (!modelo) return erroDlg(dlgMod, "Informe a marca e o modelo.");
    botao.disabled = true; erroDlg(dlgMod, ""); $("#mod-salvo").textContent = "";
    try {
      const j = await postar("/api/inventario/modelos", { tipo, modelo });
      $("#mod-salvo").textContent = `✓ Salvo em ${tipo} como “${j.modelo.modelo}”.`;
      $("#mod-nome").value = "";
      await carregarModelos();
      $("#mod-nome").focus();
    } catch (e) { erroDlg(dlgMod, e.message); } finally { botao.disabled = false; }
  }
  $("#mod-incluir").addEventListener("click", incluirModelo);
  $("#mod-nome").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); incluirModelo(); } });
  $("#mod-lista").addEventListener("click", async e => {
    const b = e.target.closest("[data-remover]");
    if (!b) return;
    b.disabled = true; erroDlg(dlgMod, "");
    try { await postar(`/api/inventario/modelos/${b.dataset.remover}/remover`, {}); await carregarModelos(); }
    catch (err) { erroDlg(dlgMod, err.message); b.disabled = false; }
  });

  // ---------- Importar planilha ----------
  const dlgImp = $("#dlg-importar");
  $("#btn-importar").addEventListener("click", () => {
    $("#imp-arquivo").value = ""; $("#imp-nome").textContent = "Clique para escolher a planilha .csv";
    $("#imp-soltar").classList.remove("com-arquivo");
    $("#imp-resultado").innerHTML = ""; $("#imp-confirmar").hidden = true; erroDlg(dlgImp, "");
    dlgImp.showModal();
  });
  $("#imp-arquivo").addEventListener("change", e => {
    const f = e.target.files[0];
    $("#imp-nome").textContent = f ? f.name : "Clique para escolher a planilha .csv";
    $("#imp-soltar").classList.toggle("com-arquivo", !!f);
    $("#imp-resultado").innerHTML = ""; $("#imp-confirmar").hidden = true;
  });
  async function importar(confirmar) {
    const f = $("#imp-arquivo").files[0];
    if (!f) return erroDlg(dlgImp, "Escolha a planilha (.csv).");
    const dados = new FormData();
    dados.append("arquivo", f); dados.append("confirmar", confirmar ? "1" : "0");
    const botoes = [$("#imp-conferir"), $("#imp-confirmar")];
    botoes.forEach(b => { b.disabled = true; });
    erroDlg(dlgImp, "");
    try {
      const j = await api("/api/inventario/importar", { method: "POST", body: dados });
      const boas = j.linhas.filter(l => l.status !== "erro").length, erros = j.linhas.length - boas;
      $("#imp-resultado").innerHTML = `
        <p class="imp-resumo ${j.confirmado ? "imp-gravado" : ""}">${j.confirmado ? `✓ ${boas} item(ns) gravado(s).` : `${boas} linha(s) pronta(s) para importar`}
          ${erros ? ` · <span class="status-erro">${erros} com erro (não ${j.confirmado ? "foram gravadas" : "serão gravadas"})</span>` : ""}</p>
        <div class="tabela-wrap imp-tabela"><table><thead><tr><th>Linha</th><th>Colaborador</th><th>Item</th><th>Resultado</th></tr></thead><tbody>
        ${j.linhas.map(l => `<tr class="imp-${l.status}"><td>${l.linha}</td><td>${esc(l.nome || l.email)}</td><td>${esc(l.item || "")}</td>
          <td><b>${{ ok: "OK", aviso: "OK, com aviso", erro: "Erro" }[l.status]}</b>${l.msgs.map(m => `<small>${esc(m)}</small>`).join("")}</td></tr>`).join("")}
        </tbody></table></div>`;
      const btn = $("#imp-confirmar");
      btn.hidden = j.confirmado || !boas;
      btn.textContent = `Confirmar importação de ${boas} linha(s)`;
      if (j.confirmado) carregar();
    } catch (e) {
      erroDlg(dlgImp, e.message);
    } finally {
      botoes.forEach(b => { b.disabled = false; });
    }
  }
  $("#imp-conferir").addEventListener("click", () => importar(false));
  $("#imp-confirmar").addEventListener("click", () => importar(true));

  // Para o assistente de IA (assistente.js): só números, sem nomes nem patrimônios.
  window.contextoAssistente = () => atual ? {
    itens_em_posse: atual.itens.map(i => ({ tipo: i.tipo, estado: i.estado, desde: i.desde })),
    trocas: atual.trocas.map(t => ({ tipo: t.tipo, motivo: t.motivo_rotulo, data: t.data })),
    pontos_positivos: atual.bonus.filter(b => !b.cancelado).map(b => ({ tipo: b.rotulo, data: b.data })),
    nota: atual.nota.nota, pendencias: atual.pendencias.map(p => p.texto),
  } : {};

  carregar().then(() => {
    const m = location.hash.match(/^#c=([0-9a-fA-F-]{36})$/);
    if (m) abrirGaveta(m[1]);
  });
})();
