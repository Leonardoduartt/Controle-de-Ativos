// Tela de Auditoria geral: filtros, indicadores, lista paginada, detalhe do registro, verificação e selo.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const form = $("#filtros"), corpo = $("#corpo"), dlg = $("#dlg-registro");
  const ROT_RES = { sucesso: "Sucesso", falha: "Falha", negado: "Negado" };
  const ROT_CRIT = { info: "Informativo", aviso: "Atenção", critico: "Crítico" };
  let pagina = 1, ultimo = null, temporizador = null;

  // ---------- período
  const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  function periodo(dias) {
    const hoje = new Date();
    form.de.value = dias === "" ? "" : iso(new Date(hoje.getFullYear(), hoje.getMonth(), hoje.getDate() - Number(dias)));
    form.ate.value = dias === "" ? "" : iso(hoje);
    document.querySelectorAll(".aud-periodos button").forEach(b => b.classList.toggle("ativo", b.dataset.dias === String(dias)));
  }
  document.querySelectorAll(".aud-periodos button").forEach(b => b.addEventListener("click", () => { periodo(b.dataset.dias); recarregar(); }));
  ["de", "ate"].forEach(n => form[n].addEventListener("change", () => {
    document.querySelectorAll(".aud-periodos button").forEach(b => b.classList.remove("ativo"));
    recarregar();
  }));
  form.querySelectorAll("select").forEach(s => s.addEventListener("change", recarregar));
  form.q.addEventListener("input", () => { clearTimeout(temporizador); temporizador = setTimeout(recarregar, 300); });
  form.addEventListener("submit", e => { e.preventDefault(); recarregar(); });
  $("#btn-limpar").addEventListener("click", () => {
    form.querySelectorAll("select").forEach(s => s.value = "");
    form.q.value = "";
    periodo("30");
    recarregar();
  });

  // atalhos nos indicadores
  document.querySelectorAll("#kpis [data-atalho]").forEach(k => k.addEventListener("click", () => {
    const a = k.dataset.atalho;
    form.categoria.value = a === "logins" ? "acesso" : "";
    form.resultado.value = a === "falhas" ? "problema" : "";
    form.criticidade.value = a === "criticos" ? "critico" : "";
    recarregar();
  }));

  // Assistente de IA: usa os mesmos filtros da tela para montar o resumo no servidor.
  window.contextoAssistente = () => Object.fromEntries(new FormData(form));

  function parametros(extra = {}) {
    const p = new URLSearchParams();
    for (const [k, v] of new FormData(form)) if (v) p.set(k, v);
    for (const [k, v] of Object.entries(extra)) p.set(k, v);
    return p;
  }

  // ---------- carga
  function recarregar() { pagina = 1; carregar(); }

  async function carregar() {
    const p = parametros({ pagina, por_pagina: 50 });
    $("#link-csv").href = `/auditoria/exportar.csv?${parametros()}`;
    erro("#erro-lista", "");
    try {
      const r = await fetch(`/api/auditoria?${p}`);
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) throw new Error(j.erro || "Não foi possível carregar a auditoria.");
      ultimo = j;
      desenhar(j);
    } catch (ex) {
      erro("#erro-lista", ex.message);
    }
  }

  function erro(sel, msg) { const a = $(sel); a.textContent = msg || ""; a.classList.toggle("visivel", !!msg); }

  // ---------- desenho
  function desenhar(j) {
    const s = j.resumo;
    $("#k-total").textContent = s.total;
    $("#k-usuarios").textContent = s.usuarios_ativos;
    $("#k-logins").textContent = s.logins;
    $("#k-logins-rec").textContent = s.logins_recusados ? `${s.logins_recusados} tentativa(s) recusada(s)` : "";
    $("#k-falhas").textContent = s.falhas;
    $("#k-criticos").textContent = s.criticos;
    document.querySelectorAll("#kpis .kpi-atencao, #kpis .kpi-pendente").forEach(k => k.classList.toggle("zerado", k.querySelector(".kpi-n").textContent === "0"));

    // pessoas no filtro (mantém a escolha)
    const sel = $("#f-usuario"), atual = sel.value;
    sel.innerHTML = `<option value="">Todas</option>` + j.usuarios.map(([e, n]) => `<option value="${esc(e)}">${esc(n)}${n !== e ? ` (${esc(e)})` : ""}</option>`).join("");
    sel.value = atual;

    barras("#g-categorias", s.por_categoria.map(([k, n]) => [rotuloCategoria(k), n]));
    barras("#g-usuarios", s.por_usuario);
    dias(s.por_dia);

    corpo.innerHTML = j.registros.map(r => `
      <tr class="aud-${r.criticidade} aud-res-${r.resultado}">
        <td class="aud-seq">${r.seq}</td>
        <td class="aud-quando" title="${esc(r.em)}">${esc(r.em_br)}</td>
        <td><span class="aud-cat aud-cat-${esc(r.categoria)}">${esc(r.categoria_rotulo)}</span></td>
        <td><b>${esc(r.acao_rotulo)}</b>${r.criticidade !== "info" ? ` <span class="aud-crit aud-crit-${r.criticidade}">${ROT_CRIT[r.criticidade]}</span>` : ""}</td>
        <td><span class="aud-res aud-res-${r.resultado}">${ROT_RES[r.resultado] || esc(r.resultado)}</span></td>
        <td>${esc(r.por_nome || r.por)}${r.por && r.por !== r.por_nome ? `<br><span class="hint">${esc(r.por)}</span>` : ""}</td>
        <td class="aud-det">${r.alvo ? `<b>${esc(r.alvo)}</b><br>` : ""}<span class="hint">${esc(r.resumo)}</span></td>
        <td class="aud-origem">${esc(r.ip_encaminhado || r.ip || "—")}<br><span class="hint" title="${esc(r.navegador)}">${esc(navegador(r.navegador))}</span></td>
        <td><button type="button" class="btn btn-sec btn-peq" data-seq="${r.seq}">Ver</button></td>
      </tr>`).join("") || `<tr><td colspan="9" class="hint">Nenhum registro com esses filtros.</td></tr>`;

    const ini = j.total ? (j.pagina - 1) * j.por_pagina + 1 : 0, fim = Math.min(j.total, j.pagina * j.por_pagina);
    $("#contagem").textContent = `${j.total} registro(s)`;
    $("#pg-info").textContent = j.total ? `${ini}–${fim} de ${j.total}` : "";
    $("#pg-ant").disabled = j.pagina <= 1;
    $("#pg-prox").disabled = fim >= j.total;
    integridade(j.integridade);
  }

  const CATS = Object.fromEntries([...form.categoria.options].filter(o => o.value).map(o => [o.value, o.textContent]));
  const rotuloCategoria = k => CATS[k] || k;

  function barras(sel, itens) {
    const max = Math.max(1, ...itens.map(x => x[1]));
    $(sel).innerHTML = itens.map(([r, n]) => `<div class="barra"><span class="barra-r" title="${esc(r)}">${esc(r)}</span>
      <span class="barra-trilho"><span class="barra-v" style="width:${(n / max * 100).toFixed(1)}%"></span></span><b class="barra-n">${n}</b></div>`).join("")
      || `<p class="hint">Sem eventos no período.</p>`;
  }

  function dias(itens) {
    const max = Math.max(1, ...itens.map(x => x[1]));
    $("#g-dias").innerHTML = itens.length ? itens.map(([d, n]) => {
      const [a, m, dd] = d.split("-");
      return `<span class="aud-dia" title="${dd}/${m}/${a}: ${n} evento(s)"><span style="height:${Math.max(4, n / max * 100)}%"></span></span>`;
    }).join("") + `<div class="aud-dias-eixo"><span>${br(itens[0][0])}</span><span>${br(itens[itens.length - 1][0])}</span></div>`
      : `<p class="hint">Sem eventos no período.</p>`;
  }
  const br = d => d.split("-").reverse().join("/");

  function navegador(ua) {
    ua = ua || "";
    const nav = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : ua ? "Outro" : "";
    const so = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "";
    return [nav, so].filter(Boolean).join(" · ");
  }

  function integridade(v) {
    if (!v) return;
    const card = $("#integridade");
    card.classList.toggle("aud-ok", v.ok);
    card.classList.toggle("aud-quebrada", !v.ok);
    $(".aud-int-icone", card).textContent = v.ok ? "🔒" : "⚠️";
    $("#int-titulo").textContent = v.ok ? "Integridade conferida" : "Atenção: o arquivo da auditoria foi alterado por fora do sistema";
    $("#int-frase").textContent = v.ok ? `${v.total} registro(s) em sequência, sem alterações. Conferido em ${v.verificado_em_br}.`
      : `A sequência quebra no registro nº ${v.quebra_em}: ${v.motivo}. Compare com o último selo recebido por e-mail e acione o time de tecnologia.`;
    $("#int-total").textContent = v.total;
    $("#int-desde").textContent = v.primeiro_em_br || "—";
    $("#int-ultimo").textContent = v.ultimo_em_br || "—";
    $("#int-hash").textContent = v.ultimo_hash ? v.ultimo_hash.slice(0, 16) + "…" : "—";
    $("#int-hash").title = v.ultimo_hash || "";
    $("#int-selo").textContent = v.ultimo_selo ? `nº ${v.ultimo_selo.n} · registro ${v.ultimo_selo.seq} · ${v.ultimo_selo_br}` : "nenhum ainda";
    $("#int-arquivos").textContent = `${v.arquivos} · ${v.tamanho_mb} MB`;
  }

  // ---------- paginação
  $("#pg-ant").addEventListener("click", () => { if (pagina > 1) { pagina--; carregar(); } });
  $("#pg-prox").addEventListener("click", () => { pagina++; carregar(); });

  // ---------- detalhe
  const linhaDl = (rot, val) => `<div><dt>${esc(rot)}</dt><dd>${val}</dd></div>`;
  corpo.addEventListener("click", e => {
    const b = e.target.closest("button[data-seq]");
    if (!b || !ultimo) return;
    const r = ultimo.registros.find(x => String(x.seq) === b.dataset.seq);
    if (!r) return;
    const ctx = r.contexto || {};
    $("#reg-titulo").textContent = `Registro nº ${r.seq} · ${r.acao_rotulo}`;
    $("#reg-dados").innerHTML = [
      linhaDl("Quando", esc(r.em_br_seg || r.em)),
      linhaDl("Categoria", esc(r.categoria_rotulo)),
      linhaDl("Resultado", `<span class="aud-res aud-res-${r.resultado}">${ROT_RES[r.resultado] || esc(r.resultado)}</span>`),
      linhaDl("Criticidade", esc(ROT_CRIT[r.criticidade] || r.criticidade)),
      linhaDl("Quem", `${esc(r.por_nome || "")}<br><span class="hint">${esc(r.por || "")}</span>`),
      linhaDl("Alvo", esc(r.alvo || "—")),
      linhaDl("IP", esc([r.ip, r.ip_encaminhado && `encaminhado: ${r.ip_encaminhado}`].filter(Boolean).join(" · ") || "—")),
      linhaDl("Navegador", `<span class="aud-quebra">${esc(r.navegador || "—")}</span>`),
      linhaDl("Requisição", esc(ctx.metodo ? `${ctx.metodo} ${ctx.rota}` : "—")),
      linhaDl("Sessão", esc(ctx.sessao || "—")),
    ].join("");
    $("#reg-detalhes").textContent = JSON.stringify(r.detalhes || {}, null, 2);
    $("#reg-prova").innerHTML = [
      linhaDl("Hash deste registro", `<code class="aud-quebra">${esc(r.hash)}</code>`),
      linhaDl("Hash do registro anterior", `<code class="aud-quebra">${esc(r.anterior || "(primeiro registro)")}</code>`),
      linhaDl("Versão do registro", esc(r.versao || 1)),
    ].join("");
    dlg.showModal();
  });
  dlg.querySelectorAll("[data-fechar]").forEach(b => b.addEventListener("click", () => dlg.close()));

  // ---------- verificar e selar
  async function postar(url, botao, textoOcupado) {
    erro("#int-erro", "");
    const original = botao.textContent;
    botao.disabled = true; botao.textContent = textoOcupado;
    try {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || !j.ok) throw new Error(j.erro || "Não foi possível concluir.");
      integridade(j.integridade);
      return j;
    } catch (ex) {
      erro("#int-erro", ex.message);
    } finally {
      botao.disabled = false; botao.textContent = original;
    }
  }
  $("#btn-verificar").addEventListener("click", async () => {
    if (await postar("/api/auditoria/verificar", $("#btn-verificar"), "Verificando…")) carregar();
  });
  $("#btn-selar").addEventListener("click", async () => {
    const j = await postar("/api/auditoria/selar", $("#btn-selar"), "Selando…");
    if (j) {
      await carregar();
      $("#int-frase").textContent = j.novo ? `Selo nº ${j.selo.n} emitido até o registro ${j.selo.seq}.`
        : `Nada novo desde o selo nº ${j.selo.n}: ele continua valendo.`;
    }
  });

  periodo("30");
  carregar();
})();
