// Estoque: saldo por modelo, movimentações, alertas de reposição e descarte de ativos.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const catalogo = JSON.parse($("#dados-estoque").textContent);
  const brData = iso => iso ? iso.slice(0, 10).split("-").reverse().join("/") : "";
  const brHora = iso => iso ? `${brData(iso)} ${iso.slice(11, 16)}` : "";
  const hojeIso = () => new Date().toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
  const quem = e => esc((e || "").split("@")[0]);

  let dados = { linhas: [], movimentos: [], descartes: [], resumo: {} };

  // Assistente de IA: informa a aba e a busca abertas; os números vêm do servidor (sem dados pessoais).
  window.contextoAssistente = () => ({
    aba: document.querySelector(".est-aba.ativa")?.dataset.aba || "saldo",
    busca: ($("#busca")?.value || "").trim().slice(0, 80),
    arquivados: !!$("#ver-arquivados")?.checked,
  });

  async function api(url, corpo) {
    let r;
    try {
      r = await fetch(url, corpo === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo) });
    } catch { throw new Error("Não foi possível falar com o servidor."); }
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.erro || "Erro inesperado no servidor.");
    return j;
  }

  function erroGeral(msg) {
    const a = $("#erro-geral");
    a.textContent = msg || "";
    a.classList.toggle("visivel", !!msg);
  }

  async function carregar() {
    try {
      dados = await api("/api/estoque");
      erroGeral("");
      desenhar();
    } catch (e) { erroGeral(e.message); }
  }

  // ---------- Desenho ----------
  const kpi = (n, rotulo, classe = "") => `<div class="kpi ${classe}"><span class="kpi-n">${n}</span><span class="kpi-r">${rotulo}</span></div>`;

  function previsao(l) {
    if (l.situacao === "arquivado") return "";
    const partes = [];
    if (l.dias_zerar !== null) partes.push(`Acaba em ~${l.dias_zerar} dia(s)`);
    if (l.consumo_90d) partes.push(`<span class="hint">${l.consumo_90d} saída(s) em 90 dias</span>`);
    return partes.join("<br>") || `<span class="hint">Sem histórico</span>`;
  }

  function desenhar() {
    const r = dados.resumo;
    $("#kpis").innerHTML = kpi(r.unidades, `Unidades disponíveis<small>${r.modelos} modelo(s)</small>`)
      + kpi(r.abaixo, "Abaixo do ideal", r.abaixo ? "kpi-pendente" : "zerado")
      + kpi(r.atencao, "Devem baixar em 30 dias", r.atencao ? "kpi-atencao" : "zerado")
      + kpi(r.aguardando, `Aguardando descarte<small>${r.descartados_12m} descartado(s) em 12 meses</small>`, r.aguardando ? "kpi-atencao" : "");

    const criticos = dados.linhas.filter(l => ["divergente", "zerado", "abaixo", "atencao"].includes(l.situacao));
    $("#alertas").innerHTML = criticos.length ? `<div class="est-alertas" role="status">${criticos.map(l => {
      const texto = l.situacao === "divergente" ? `saldo negativo (${l.saldo}): confira com uma contagem`
        : l.situacao === "atencao" ? `deve ficar abaixo do ideal em ~${l.dias_ideal} dia(s)`
        : `${l.saldo} de ${l.ideal} (ideal)`;
      return `<div class="est-alerta est-${l.situacao}"><b>${esc(l.nome)}</b> ${esc(texto)}${l.sugestao ? ` · <span>sugestão: repor ${l.sugestao}</span>` : ""}</div>`;
    }).join("")}</div>` : "";

    desenharSaldo();
    $("#t-movimentos").innerHTML = dados.movimentos.map(m => `<tr class="${m.estornado ? "est-riscado" : ""}">
      <td style="white-space:nowrap">${brHora(m.em)}</td><td>${esc(m.tipo_rotulo)}</td><td>${esc(m.produto)}</td>
      <td>${m.qtd > 0 ? "+" : ""}${m.qtd || "—"}</td><td>${m.saldo}</td><td>${esc(m.motivo)}${m.estornado ? ` <span class="hint">(estornado)</span>` : ""}</td><td>${quem(m.por)}</td></tr>`).join("")
      || `<tr><td colspan="7" class="hint">Nenhuma movimentação ainda.</td></tr>`;

    const aguardando = dados.descartes.filter(x => x.status === "aguardando").length;
    $("#selo-descartes").textContent = aguardando ? `(${aguardando})` : "";
    $("#t-descartes").innerHTML = dados.descartes.map(x => {
      const f = x.final || {};
      const classe = x.status === "descartado" ? "status-ok" : x.status === "aguardando" ? "status-sim" : "hint";
      const acoes = x.status === "aguardando"
        ? `<button class="btn btn-sec btn-peq" data-descarte="concluir" data-id="${x.id}">Concluir</button> <button class="btn btn-sec btn-peq" data-descarte="cancelar" data-id="${x.id}">Cancelar</button>`
        : x.status === "descartado" ? `<button class="btn btn-sec btn-peq" data-descarte="corrigir" data-id="${x.id}">Corrigir</button>` : "";
      return `<tr><td class="${classe}">${esc(x.status_rotulo)}</td>
        <td><b>${esc(x.nome)}</b>${x.patrimonio ? `<br><span class="hint">Patr./série ${esc(x.patrimonio)}</span>` : ""}${x.colaborador ? `<br><span class="hint">Veio de ${esc(x.colaborador)}</span>` : ""}</td>
        <td>${x.quantidade}</td><td>${esc(x.motivo_rotulo)}${x.detalhe ? `<br><span class="hint">${esc(x.detalhe)}</span>` : ""}</td>
        <td>${brData(f.data)}</td><td>${esc(x.destino_rotulo)}${x.sanitizacao_rotulo ? `<br><span class="hint">${esc(x.sanitizacao_rotulo)}</span>` : ""}</td>
        <td>${esc(f.local || "")}${f.documento_empresa ? `<br><span class="hint">${esc(f.documento_empresa)}</span>` : ""}</td>
        <td>${esc(f.documento || "")}${f.responsavel ? `<br><span class="hint">Resp.: ${esc(f.responsavel)}</span>` : ""}</td>
        <td class="est-acoes">${acoes}</td></tr>`;
    }).join("") || `<tr><td colspan="9" class="hint">Nenhum descarte registrado.</td></tr>`;
  }

  function desenharSaldo() {
    const q = $("#busca").value.toLowerCase().trim(), arquivados = $("#ver-arquivados").checked;
    const linhas = dados.linhas.filter(l => (arquivados || l.situacao !== "arquivado")
      && (!q || `${l.grupo || ""} ${l.nome} ${l.local || ""}`.toLowerCase().includes(q)));
    $("#t-saldo").innerHTML = linhas.map(l => {
      const ativo = l.situacao !== "arquivado";
      return `<tr>
        <td><b>${esc(l.nome)}</b>${l.grupo ? `<br><span class="hint">${esc(l.grupo)}</span>` : ""}${l.obs ? `<br><span class="hint">${esc(l.obs)}</span>` : ""}</td>
        <td class="est-saldo">${l.saldo_texto ? esc(l.saldo_texto) : l.saldo}</td><td>${l.em_uso || "—"}</td><td>${l.ideal || "—"}</td>
        <td><span class="est-selo est-${l.situacao}">${esc(l.situacao_rotulo)}</span></td>
        <td>${previsao(l)}</td><td>${esc(l.local || "")}</td>
        <td class="est-acoes"><div class="est-acoes-grupo">${ativo ? `<button class="btn btn-sec btn-peq" data-linha="mov" data-id="${l.id}">Movimentar</button>
          <button class="btn btn-sec btn-peq" data-linha="editar" data-id="${l.id}">Editar</button>
          <button class="btn btn-sec btn-peq" data-linha="descartar" data-id="${l.id}"${l.saldo > 0 ? "" : " disabled title=\"Sem saldo disponível\""}>Descartar</button>
          <button class="btn btn-sec btn-peq" data-linha="arquivar" data-id="${l.id}">Arquivar</button>`
        : `<button class="btn btn-sec btn-peq" data-linha="reativar" data-id="${l.id}">Reativar</button>`}
          <button class="btn btn-perigo btn-peq" data-linha="excluir" data-id="${l.id}">Excluir</button></div></td></tr>`;
    }).join("") || `<tr><td colspan="8" class="hint">${dados.linhas.length ? "Nada encontrado." : "Nenhum ativo cadastrado. Use “Cadastrar ativo” para começar."}</td></tr>`;
  }

  // ---------- Abas e filtros ----------
  const CSV = { saldo: "", movimentos: "?o=movimentos", descartes: "?o=descartes" };
  $$(".est-aba").forEach(b => b.addEventListener("click", () => {
    $$(".est-aba").forEach(x => x.classList.toggle("ativa", x === b));
    $$("[data-painel]").forEach(p => { p.hidden = p.dataset.painel !== b.dataset.aba; });
    $("#link-csv").href = "/estoque/exportar.csv" + CSV[b.dataset.aba];
  }));
  $("#busca").addEventListener("input", desenharSaldo);
  $("#ver-arquivados").addEventListener("change", desenharSaldo);

  // ---------- Diálogos ----------
  $$("dialog [data-fechar]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
  const erroDlg = (dlg, msg) => { const a = $("[data-erro]", dlg); a.textContent = msg || ""; a.classList.toggle("visivel", !!msg); };
  const campo = (dlg, nome) => $(`[name=${nome}]`, dlg);
  function abrir(dlg) { erroDlg(dlg, ""); dlg.showModal(); }
  function ligar(dlg, montar) {
    $("form", dlg).addEventListener("submit", async e => {
      e.preventDefault();
      const botao = $("button[type=submit]", dlg);
      botao.disabled = true;
      erroDlg(dlg, "");
      try { await montar(); dlg.close(); await carregar(); }
      catch (ex) { erroDlg(dlg, ex.message); }
      finally { botao.disabled = false; }
    });
  }
  function ligarTipo(raiz) {
    const tipo = campo(raiz, "tipo"), outro = $(".so-outro", raiz);
    const ajustar = () => {
      outro.hidden = tipo.value !== "Outro";
      $("#dl-modelos").innerHTML = (catalogo[tipo.value] || []).map(m => `<option value="${esc(m)}"></option>`).join("");
    };
    tipo.addEventListener("change", ajustar);
    tipo.addEventListener("focus", ajustar);
    campo(raiz, "marca_modelo").addEventListener("focus", ajustar);
    return ajustar;
  }
  const lerCampos = (dlg, nomes) => Object.fromEntries(nomes.map(n => [n, campo(dlg, n).value.trim()]));
  const achar = id => dados.linhas.find(l => l.id === id);

  // Cadastro e edição
  const dlgLinha = $("#dlg-linha"), ajustarLinha = ligarTipo(dlgLinha);
  let editando = null;
  function abrirLinha(l = null) {
    editando = l;
    $("#linha-titulo").textContent = l ? "Editar ativo" : "Cadastrar ativo";
    for (const [k, padrao] of [["tipo", ""], ["descricao", ""], ["marca_modelo", ""], ["grupo", ""], ["saldo", "0"], ["em_uso", "0"], ["ideal", "0"], ["saldo_texto", ""], ["local", ""], ["obs", ""]])
      campo(dlgLinha, k).value = l ? l[k] ?? padrao : padrao;
    $("#dl-grupos").innerHTML = [...new Set(dados.linhas.map(x => x.grupo).filter(Boolean))].map(g => `<option value="${esc(g)}"></option>`).join("");
    ajustarLinha();
    abrir(dlgLinha);
  }
  ligar(dlgLinha, () => {
    const c = lerCampos(dlgLinha, ["tipo", "descricao", "marca_modelo", "grupo", "saldo", "em_uso", "ideal", "saldo_texto", "local", "obs"]);
    return api(editando ? `/api/estoque/linhas/${editando.id}` : "/api/estoque/linhas", c);
  });
  $("#btn-novo").addEventListener("click", () => abrirLinha());

  // Movimentação manual
  const dlgMov = $("#dlg-mov");
  let linhaMov = null;
  function ajustarMov() {
    const ajuste = campo(dlgMov, "tipo").value === "ajuste";
    $("#mov-rotulo-qtd").textContent = ajuste ? "Saldo contado" : "Quantidade";
  }
  campo(dlgMov, "tipo").addEventListener("change", ajustarMov);
  function abrirMov(l) {
    linhaMov = l;
    $("#mov-item").textContent = `${l.nome} · saldo atual: ${l.saldo}`;
    campo(dlgMov, "tipo").value = "entrada";
    campo(dlgMov, "quantidade").value = "1";
    campo(dlgMov, "motivo").value = "";
    ajustarMov();
    abrir(dlgMov);
  }
  ligar(dlgMov, () => api(`/api/estoque/linhas/${linhaMov.id}/movimento`, lerCampos(dlgMov, ["tipo", "quantidade", "motivo"])));

  // Descarte
  const dlgDescarte = $("#dlg-descarte"), ajustarDescarte = ligarTipo(dlgDescarte);
  const NOMES_FINAL = ["data_descarte", "destino", "local_descarte", "documento_empresa", "documento", "responsavel", "sanitizacao", "obs_descarte"];
  let linhaDescarte = null;
  function limparFinal(dlg, f = {}) {
    const mapa = { data_descarte: f.data, destino: f.destino, local_descarte: f.local, documento_empresa: f.documento_empresa,
                   documento: f.documento, responsavel: f.responsavel, sanitizacao: f.sanitizacao, obs_descarte: f.obs };
    for (const n of NOMES_FINAL) campo(dlg, n).value = mapa[n] || "";
    if (!f.data) campo(dlg, "data_descarte").value = hojeIso();
    campo(dlg, "data_descarte").max = hojeIso();
  }
  const jaDescartado = campo(dlgDescarte, "ja_descartado");
  jaDescartado.addEventListener("change", () => { $("#descarte-final").hidden = !jaDescartado.checked; });
  function abrirDescarte(l = null) {
    linhaDescarte = l;
    $("#descarte-avulso").hidden = !!l;
    $("#descarte-item").textContent = l ? `${l.nome} · ${l.saldo} disponível(is). A quantidade sai do saldo.`
      : "Para um ativo que já estava fora do estoque (por exemplo, guardado sem cadastro). Para tirar do saldo, use “Descartar” na linha do item.";
    for (const n of ["tipo", "descricao", "marca_modelo", "patrimonio", "motivo", "data_aquisicao", "detalhe", "valor_residual"]) campo(dlgDescarte, n).value = "";
    campo(dlgDescarte, "motivo").value = "depreciado";
    campo(dlgDescarte, "quantidade").value = "1";
    jaDescartado.checked = false;
    $("#descarte-final").hidden = true;
    limparFinal(dlgDescarte);
    ajustarDescarte();
    abrir(dlgDescarte);
  }
  ligar(dlgDescarte, () => {
    const c = lerCampos(dlgDescarte, ["tipo", "descricao", "marca_modelo", "patrimonio", "quantidade", "motivo", "data_aquisicao", "detalhe", "valor_residual", ...NOMES_FINAL]);
    return api("/api/estoque/descartes", { ...c, linha_id: linhaDescarte ? linhaDescarte.id : "", ja_descartado: jaDescartado.checked });
  });
  $("#btn-descarte").addEventListener("click", () => abrirDescarte());

  const dlgConcluir = $("#dlg-concluir"), dlgCancelar = $("#dlg-cancelar");
  let descarteAtual = null;
  function abrirConcluir(x, corrigir) {
    descarteAtual = x;
    $("#concluir-titulo").textContent = corrigir ? "Corrigir dados do descarte" : "Concluir descarte";
    $("#concluir-item").textContent = `${x.nome}${x.patrimonio ? ` · patr./série ${x.patrimonio}` : ""} · ${x.quantidade} unidade(s). ${corrigir ? "A correção fica no histórico." : "Depois de concluído, o descarte não pode ser cancelado."}`;
    limparFinal(dlgConcluir, x.final || {});
    abrir(dlgConcluir);
  }
  ligar(dlgConcluir, () => api(`/api/estoque/descartes/${descarteAtual.id}/concluir`, lerCampos(dlgConcluir, NOMES_FINAL)));
  ligar(dlgCancelar, () => api(`/api/estoque/descartes/${descarteAtual.id}/cancelar`, { motivo: campo(dlgCancelar, "motivo").value }));

  // Exclusão: motivo + ciência -> código por e-mail -> exclusão definitiva
  const dlgExcluir = $("#dlg-excluir"), motivoExcluir = $("#excluir-motivo"), botaoExcluir = $("#excluir-ok");
  let linhaExcluir = null, naEtapa2 = false;
  function etapaExcluir(segunda) {
    naEtapa2 = segunda;
    $("#excluir-etapa1").hidden = segunda;
    $("#excluir-etapa2").hidden = !segunda;
    botaoExcluir.textContent = segunda ? "Excluir definitivamente" : "Enviar código por e-mail";
  }
  async function pedirCodigoExcluir() {
    const j = await api(`/api/estoque/linhas/${linhaExcluir.id}/excluir/codigo`, { motivo: motivoExcluir.value });
    $("#excluir-destino").textContent = j.destino;
    $("#excluir-validade").textContent = j.validade_min;
    etapaExcluir(true);
    $("#excluir-codigo").focus();
  }
  function abrirExcluir(l) {
    linhaExcluir = l;
    $("#excluir-qual").textContent = `${l.nome} · saldo: ${l.saldo_texto || l.saldo} · em uso: ${l.em_uso || 0}`;
    motivoExcluir.value = "";
    $("#excluir-ciente").checked = false;
    $("#excluir-codigo").value = "";
    etapaExcluir(false);
    abrir(dlgExcluir);
  }
  $("#excluir-reenviar").addEventListener("click", async () => {
    erroDlg(dlgExcluir, "");
    try { await pedirCodigoExcluir(); } catch (ex) { erroDlg(dlgExcluir, ex.message); }
  });
  $("form", dlgExcluir).addEventListener("submit", async e => {
    e.preventDefault();
    erroDlg(dlgExcluir, "");
    botaoExcluir.disabled = true;
    try {
      if (naEtapa2) {
        await api(`/api/estoque/linhas/${linhaExcluir.id}/excluir`, { motivo: motivoExcluir.value, ciente: true, codigo: $("#excluir-codigo").value.trim() });
        dlgExcluir.close();
        await carregar();
      } else {
        if (!$("#excluir-ciente").checked) throw new Error("Marque que você entende que a exclusão é definitiva.");
        await pedirCodigoExcluir();
      }
    } catch (ex) { erroDlg(dlgExcluir, ex.message); }
    finally { botaoExcluir.disabled = false; }
  });

  // Botões das tabelas
  $("#t-saldo").addEventListener("click", async e => {
    const b = e.target.closest("button[data-linha]");
    if (!b) return;
    const l = achar(b.dataset.id);
    if (b.dataset.linha === "mov") abrirMov(l);
    else if (b.dataset.linha === "editar") abrirLinha(l);
    else if (b.dataset.linha === "descartar") abrirDescarte(l);
    else if (b.dataset.linha === "excluir") abrirExcluir(l);
    else {
      try { await api(`/api/estoque/linhas/${l.id}/arquivo`, { ativo: b.dataset.linha === "reativar" }); await carregar(); }
      catch (ex) { erroGeral(ex.message); }
    }
  });
  $("#t-descartes").addEventListener("click", e => {
    const b = e.target.closest("button[data-descarte]");
    if (!b) return;
    const x = dados.descartes.find(d => d.id === b.dataset.id);
    if (b.dataset.descarte === "cancelar") {
      descarteAtual = x;
      $("#cancelar-item").textContent = `${x.nome} · ${x.quantidade} unidade(s).${x.linha_id ? " Volta ao saldo disponível." : ""}`;
      campo(dlgCancelar, "motivo").value = "";
      abrir(dlgCancelar);
    } else abrirConcluir(x, b.dataset.descarte === "corrigir");
  });

  carregar();
})();
