// Formulário do termo: máscaras, ativos (com checklist do Anexo I e fotos),
// acessórios, resumo ao vivo e envio.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const form = $("#form");
  const { padroes, modelos } = JSON.parse($("#dados-form").textContent);
  let uid = 0;

  // ---------- Máscaras ----------
  const mascara = (el, fn) => el.addEventListener("input", () => { el.value = fn(el.value.replace(/\D/g, "")); });
  mascara($("#cpf"), d => d.slice(0, 11).replace(/(\d{3})(\d)/, "$1.$2").replace(/(\d{3})(\d)/, "$1.$2").replace(/(\d{3})(\d{1,2})$/, "$1-$2"));
  mascara($("#cep"), d => d.slice(0, 8).replace(/(\d{5})(\d)/, "$1-$2"));
  mascara($("#telefone"), d => d.slice(0, 11).replace(/^(\d{2})(\d)/, "($1) $2").replace(/(\d)(\d{4})$/, "$1-$2"));

  // ---------- Entrega x devolução ----------
  const tipoTermo = () => ($("[name=tipo_termo]:checked") || {}).value || "entrega";
  // Elementos com data-devolucao trocam de texto conforme o tipo escolhido.
  function aplicarTextos(raiz = document) {
    const dev = tipoTermo() === "devolucao";
    $$("[data-devolucao]", raiz).forEach(el => {
      if (el.dataset.entrega === undefined) el.dataset.entrega = el.textContent;
      el.textContent = dev ? el.dataset.devolucao : el.dataset.entrega;
    });
  }
  $$("[name=tipo_termo]").forEach(r => r.addEventListener("change", () => aplicarTextos()));

  // ---------- Endereço pelo CEP (BrasilAPI, via servidor) ----------
  let ultimoCep = "", consulta = 0;
  const statusCep = (msg, tipo = "") => { const s = $("#cep-status"); s.textContent = msg; s.className = "hint " + tipo; };
  async function buscarCep() {
    const d = $("#cep").value.replace(/\D/g, "");
    if (d.length !== 8 || d === ultimoCep) return;
    ultimoCep = d;
    const minha = ++consulta;
    $("#cep-carregando").hidden = false;
    statusCep("Buscando endereço…");
    try {
      const r = await fetch(`/api/cep/${d}`);
      const j = await r.json().catch(() => ({}));
      if (minha !== consulta) return;  // o CEP mudou enquanto buscava
      if (!r.ok || !j.ok) {
        if (r.status >= 500) ultimoCep = "";  // serviço fora do ar: permite tentar de novo ao sair do campo
        statusCep(j.erro || "Não foi possível buscar o CEP. Preencha o endereço à mão.", "aviso");
        return;
      }
      const preencher = (id, v) => { const el = $("#" + id); el.value = v || ""; };
      preencher("logradouro", j.logradouro); preencher("bairro", j.bairro);
      preencher("cidade", j.cidade); $("#uf").value = j.uf || "";
      statusCep(j.logradouro ? "Endereço encontrado. Confira e informe o número." : "CEP geral da cidade: informe rua e bairro.", "ok");
      $(j.logradouro ? "#numero" : "#logradouro").focus();
      form.dispatchEvent(new Event("input"));
    } catch {
      if (minha === consulta) { ultimoCep = ""; statusCep("Não foi possível falar com o servidor para buscar o CEP.", "aviso"); }
    } finally {
      if (minha === consulta) $("#cep-carregando").hidden = true;
    }
  }
  $("#cep").addEventListener("input", buscarCep);
  $("#cep").addEventListener("blur", buscarCep);  // repete só se a última tentativa falhou

  // Mesma montagem do servidor (gerador.montar_endereco): é assim que sai no termo.
  function montarEndereco(c) {
    const partes = [c.logradouro, c.numero ? `Nº ${c.numero}` : "", c.complemento, c.bairro,
                    [c.cidade, c.uf].filter(Boolean).join(" - ")];
    return partes.filter(Boolean).join(", ");
  }

  // ---------- Colaborador do Microsoft 365 (Graph, via servidor) ----------
  const busca = $("#busca-colab"), listaBusca = $("#busca-colab-lista");
  const AJUDA_BUSCA = $("#busca-colab-status").textContent;
  let resultados = [], marcado = -1, consultaBusca = 0, esperaBusca;
  const statusBusca = (msg, tipo = "") => { const s = $("#busca-colab-status"); s.textContent = msg; s.className = "hint " + tipo; };
  const carregandoBusca = sim => { $("#busca-colab-carregando").hidden = !sim; };
  function fecharLista() { listaBusca.hidden = true; busca.setAttribute("aria-expanded", "false"); marcado = -1; }
  function desenharLista(msgVazio) {
    listaBusca.innerHTML = resultados.length
      ? resultados.map((c, i) => `<li role="option" data-i="${i}" class="${i === marcado ? "marcado" : ""}" aria-selected="${i === marcado}">` +
                                 `${esc(c.nome)}<small>${esc(c.email)}</small></li>`).join("")
      : `<li class="vazio">${esc(msgVazio)}</li>`;
    listaBusca.hidden = false;
    busca.setAttribute("aria-expanded", "true");
  }
  async function buscarColaboradores() {
    const texto = busca.value.trim(), minha = ++consultaBusca;
    if (texto.length < 2) { resultados = []; fecharLista(); carregandoBusca(false); return; }
    carregandoBusca(true);
    try {
      const r = await fetch(`/api/colaboradores?busca=${encodeURIComponent(texto)}`);
      const j = await r.json().catch(() => ({}));
      if (minha !== consultaBusca) return;  // a pessoa continuou digitando
      if (!r.ok || !j.ok) { fecharLista(); statusBusca(j.erro || "Não foi possível buscar no Microsoft 365. Preencha à mão.", "aviso"); return; }
      resultados = j.colaboradores;
      marcado = resultados.length ? 0 : -1;
      desenharLista("Ninguém encontrado. Busque pelo início do nome, do sobrenome ou do e-mail.");
    } catch {
      if (minha === consultaBusca) statusBusca("Não foi possível falar com o servidor para buscar no Microsoft 365.", "aviso");
    } finally {
      if (minha === consultaBusca) carregandoBusca(false);
    }
  }
  async function escolher(c) {
    fecharLista();
    busca.value = c.nome;
    statusBusca(`Carregando os dados de ${c.nome}…`);
    carregandoBusca(true);
    const minha = ++consultaBusca;
    try {
      const r = await fetch(`/api/colaboradores/${encodeURIComponent(c.id)}`);
      const j = await r.json().catch(() => ({}));
      if (minha !== consultaBusca) return;
      if (r.status === 403) return statusBusca("Você não tem permissão para ver os dados pessoais deste colaborador. Preencha à mão.", "aviso");
      if (!r.ok || !j.ok) return statusBusca(j.erro || "Não foi possível carregar os dados. Preencha à mão.", "aviso");
      preencherColaborador(j);
    } catch {
      if (minha === consultaBusca) statusBusca("Não foi possível falar com o servidor para carregar os dados.", "aviso");
    } finally {
      if (minha === consultaBusca) carregandoBusca(false);
    }
  }
  function preencherColaborador(j) {
    for (const k of ["nome", "email", "telefone", "cep", "logradouro", "numero", "complemento", "bairro", "cidade", "uf", "data_inicio"])
      $("#" + k).value = j[k] || "";
    $("#cpf").value = ""; $("#rg").value = "";  // nunca aproveita CPF/RG de quem estava antes no formulário
    ultimoCep = (j.cep || "").replace(/\D/g, "");  // endereço já completado pelo servidor: não consulta o CEP de novo
    statusCep(j.cep ? "Endereço do Microsoft 365. Confira." : "Digite o CEP para preencher o endereço.", j.cep ? "ok" : "");
    const nomes = { telefone: "Telefone", cep: "CEP", logradouro: "Rua", numero: "Número", bairro: "Bairro",
                    cidade: "Cidade", uf: "UF", data_inicio: "Início na empresa" };
    const faltam = Object.keys(nomes).filter(k => !j[k]).map(k => nomes[k]);
    // sem a permissão "ver termos e dados pessoais" o servidor não manda telefone nem endereço
    const oculto = j.dados_ocultos ? " Telefone e endereço não são exibidos para o seu usuário: preencha à mão." : "";
    statusBusca(`Dados de ${j.nome} carregados. Digite CPF e RG${faltam.length ? ` e complete: ${faltam.join(", ")}` : ""}.${oculto}`,
                faltam.length ? "aviso" : "ok");
    form.dispatchEvent(new Event("input"));
    $("#cpf").focus();
  }
  busca.addEventListener("input", () => { clearTimeout(esperaBusca); esperaBusca = setTimeout(buscarColaboradores, 250); });
  busca.addEventListener("keydown", e => {
    if (e.key === "Enter") e.preventDefault();  // Enter aqui não envia o formulário
    if (listaBusca.hidden || !resultados.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      marcado = (marcado + (e.key === "ArrowDown" ? 1 : -1) + resultados.length) % resultados.length;
      desenharLista();
    } else if (e.key === "Enter" && marcado >= 0) escolher(resultados[marcado]);
    else if (e.key === "Escape") { e.preventDefault(); fecharLista(); }
  });
  listaBusca.addEventListener("mousedown", e => {  // mousedown: acontece antes do blur que fecha a lista
    const li = e.target.closest("li[data-i]");
    e.preventDefault();
    if (li) escolher(resultados[+li.dataset.i]);
  });
  busca.addEventListener("blur", fecharLista);

  // ---------- Ativos e acessórios ----------
  function renumerar() {
    $$("#ativos .ativo").forEach((b, i) => { $(".n", b).textContent = i + 1; });
    $$("#acessorios .acessorio").forEach((b, i) => { $(".n", b).textContent = i + 1; });
    $("#vazio-itens").style.display = $$("#ativos .ativo, #acessorios .acessorio").length ? "none" : "";
    atualizarResumo();
  }
  function remover(bloco) { bloco.remove(); renumerar(); revalidar(); }

  // Aplica ao checklist o padrão sugerido para o tipo (Notebook, Desktop, Monitor).
  function aplicarPadrao(bloco, tipo) {
    const p = padroes[tipo];
    if (!p) return;
    for (const grupo of ["fisico", "funcional"]) {
      for (const [item, status] of Object.entries(p[grupo])) {
        const r = $(`.ck-linha[data-grupo="${grupo}"][data-item="${item}"] input[value="${status}"]`, bloco);
        if (r) r.checked = true;
      }
    }
    $("[name=seg_na]", bloco).checked = p.seguranca.na;
    $$("[name=seg]", bloco).forEach(c => { c.checked = !!p.seguranca.itens[c.value]; });
    $(".ck-aviso", bloco).textContent = `Checklist sugerido para ${tipo}. Revise e marque “Avaria”/“Falha” se encontrar algum problema.`;
    atualizarChecklist(bloco);
  }

  // Mostra a observação como obrigatória em avaria/falha e resume o checklist no título.
  function atualizarChecklist(bloco) {
    let problemas = 0;
    $$(".ck-linha", bloco).forEach(l => {
      const v = ($("input:checked", l) || {}).value;
      const ruim = v === "avaria" || v === "falha";
      problemas += ruim;
      l.classList.toggle("ruim", ruim);
      $(".ck-obs", l).placeholder = ruim ? "Descreva o problema (obrigatório)" : "Observação";
    });
    const na = $("[name=seg_na]", bloco).checked;
    $(".seg-itens", bloco).classList.toggle("desativado", na);
    $$("[name=seg]", bloco).forEach(c => { c.disabled = na; });
    const r = $(".ck-resumo", bloco);
    r.textContent = problemas ? `${problemas} item(ns) com problema` : "tudo OK";
    r.className = "ck-resumo " + (problemas ? "tem-problema" : "sem-problema");
  }

  // Marca/Modelo: lista do tipo (gerador.MODELOS) + "Outro…", que abre a caixa de texto.
  // Tipo sem lista: só a caixa de texto. O valor do termo é sempre o da caixa marca_modelo.
  const OUTRO_MODELO = "__outro__";
  function listaModelos(bloco, tipo) {
    const sel = $("[name=modelo_lista]", bloco), campo = $("[name=marca_modelo]", bloco), lista = modelos[tipo];
    sel.length = 1;
    for (const m of lista || []) sel.add(new Option(m, m));
    if (lista) sel.add(new Option("Outro…", OUTRO_MODELO));
    sel.hidden = !lista;
    sel.value = "";
    campo.hidden = !!lista;
    campo.value = "";
  }

  function addAtivo(focar) {
    const frag = $("#tpl-ativo").content.cloneNode(true);
    const bloco = $(".ativo", frag);
    const id = ++uid;
    $$(".ck-linha", bloco).forEach(l => {
      $$("input[type=radio]", l).forEach(r => { r.name = `ck${id}-${l.dataset.grupo}-${l.dataset.item}`; });
    });
    bloco._fotos = { equipamento: [], serie: [] };
    $(".remover", bloco).addEventListener("click", () => remover(bloco));
    $("[name=tipo]", bloco).addEventListener("change", e => { aplicarPadrao(bloco, e.target.value); listaModelos(bloco, e.target.value); });
    $("[name=modelo_lista]", bloco).addEventListener("change", e => {
      const campo = $("[name=marca_modelo]", bloco), outro = e.target.value === OUTRO_MODELO;
      campo.hidden = !outro;
      campo.value = outro ? "" : e.target.value;
      if (outro) campo.focus();
    });
    bloco.addEventListener("change", () => atualizarChecklist(bloco));
    $$("[data-fotos]", bloco).forEach(area => configurarFotos(bloco, area));
    aplicarTextos(bloco);
    aplicarPadrao(bloco, "Notebook");  // marca algo desde o início; muda ao escolher o tipo
    $(".ck-aviso", bloco).textContent = "Escolha o tipo de ativo: o checklist é sugerido conforme o equipamento. Revise antes de gerar.";
    $("#ativos").appendChild(frag);
    renumerar();
    if (focar) { bloco.scrollIntoView({ block: "center" }); $("select", bloco).focus(); }
  }

  function addAcessorio(focar) {
    const frag = $("#tpl-acessorio").content.cloneNode(true);
    const bloco = $(".acessorio", frag);
    bloco._fotos = { equipamento: [], serie: [] };
    $$("[data-fotos]", bloco).forEach(area => configurarFotos(bloco, area));
    $(".remover", bloco).addEventListener("click", () => remover(bloco));
    // Marca/Modelo do acessório: sugestões do tipo (lista fixa + cadastrados no Controle de ativos), aceita outro texto.
    const sugestoes = document.createElement("datalist");
    sugestoes.id = "dl-acess-" + (++uid);
    bloco.appendChild(sugestoes);
    $("[name=marca_modelo]", bloco).setAttribute("list", sugestoes.id);
    $("[name=marca_modelo]", bloco).setAttribute("autocomplete", "off");
    $("[name=tipo]", bloco).addEventListener("change", e => {
      const outro = e.target.value === "Outro";
      $(".so-outro", bloco).hidden = !outro;
      sugestoes.innerHTML = (modelos[e.target.value] || []).map(m => `<option value="${esc(m)}"></option>`).join("");
      if (outro) $("[name=descricao]", bloco).focus();
    });
    $("#acessorios").appendChild(frag);
    renumerar();
    if (focar) { bloco.scrollIntoView({ block: "center" }); $("select", bloco).focus(); }
  }
  $("#btn-add").addEventListener("click", () => addAtivo(true));
  $("#btn-add-acessorio").addEventListener("click", () => addAcessorio(true));

  // ---------- Fotos (reduzidas no navegador para o PDF não ficar pesado) ----------
  function reduzir(arquivo, max = 1600) {
    return new Promise((ok, falha) => {
      const img = new Image();
      const url = URL.createObjectURL(arquivo);
      img.onload = () => {
        const escala = Math.min(1, max / Math.max(img.width, img.height));
        const c = document.createElement("canvas");
        c.width = Math.round(img.width * escala); c.height = Math.round(img.height * escala);
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        ok(c.toDataURL("image/jpeg", 0.82));
      };
      img.onerror = () => { URL.revokeObjectURL(url); falha(new Error("Imagem inválida")); };
      img.src = url;
    });
  }
  function configurarFotos(bloco, area) {
    const tipo = area.dataset.fotos, max = +area.dataset.max;
    const input = $("input[type=file]", area), thumbs = $(".thumbs", area);
    const desenhar = () => {
      thumbs.innerHTML = "";
      bloco._fotos[tipo].forEach((src, i) => {
        const fig = document.createElement("figure");
        fig.innerHTML = `<img alt="Foto ${i + 1}"><button type="button" title="Remover foto">×</button>`;
        $("img", fig).src = src;
        $("button", fig).addEventListener("click", () => { bloco._fotos[tipo].splice(i, 1); desenhar(); });
        thumbs.appendChild(fig);
      });
    };
    input.addEventListener("change", async () => {
      const arquivos = [...input.files];
      input.value = "";
      const espaco = max - bloco._fotos[tipo].length;
      if (arquivos.length > espaco) alert(`Limite de ${max} fotos. ${espaco > 0 ? `Só as ${espaco} primeiras foram adicionadas.` : ""}`);
      for (const f of arquivos.slice(0, Math.max(0, espaco))) {
        try { bloco._fotos[tipo].push(await reduzir(f)); } catch { alert(`Não foi possível ler “${f.name}”.`); }
      }
      desenhar();
    });
  }

  // ---------- Coleta ----------
  function coletarAtivo(b) {
    const ck = { fisico: {}, funcional: {}, seguranca: { na: $("[name=seg_na]", b).checked, itens: {} } };
    $$(".ck-linha", b).forEach(l => {
      ck[l.dataset.grupo][l.dataset.item] = { status: ($("input:checked", l) || {}).value || "", obs: $(".ck-obs", l).value.trim() };
    });
    $$("[name=seg]", b).forEach(c => { ck.seguranca.itens[c.value] = c.checked; });
    return {
      tipo: $("[name=tipo]", b).value,
      marca_modelo: $("[name=marca_modelo]", b).value.trim(),
      patrimonio: $("[name=patrimonio]", b).value.trim(),
      estado: $("[name=estado]", b).value,
      checklist: ck,
      fotos_equipamento: b._fotos.equipamento,
      fotos_serie: b._fotos.serie,
    };
  }
  function coletarAcessorio(b) {
    const v = n => $(`[name=${n}]`, b).value.trim();
    return {
      tipo: v("tipo"), descricao: v("tipo") === "Outro" ? v("descricao") : "", quantidade: parseInt(v("quantidade"), 10) || 0,
      marca_modelo: v("marca_modelo"), patrimonio: v("patrimonio"), estado: v("estado"), obs: v("obs"),
      fotos_equipamento: b._fotos.equipamento, fotos_serie: b._fotos.serie,
    };
  }
  function coletar() {
    const v = id => $("#" + id).value.trim();
    return {
      tipo_termo: tipoTermo(),
      responsavel_empresa: ($("[name=responsavel_empresa]:checked") || {}).value || null,
      colaborador: {
        nome: v("nome"), cpf: v("cpf"), rg: v("rg"), telefone: v("telefone"), cep: v("cep"),
        logradouro: v("logradouro"), numero: v("numero"), complemento: v("complemento"), bairro: v("bairro"),
        cidade: v("cidade"), uf: v("uf"), data_inicio: v("data_inicio"), email: v("email"),
      },
      ativos: $$("#ativos .ativo").map(coletarAtivo),
      acessorios: $$("#acessorios .acessorio").map(coletarAcessorio),
    };
  }

  // Para o assistente de IA (assistente.js): só os itens, sem fotos e sem dados do colaborador.
  window.contextoAssistente = () => {
    const d = coletar();
    return {
      tipo_termo: d.tipo_termo,
      acessorios: d.acessorios.map(({ fotos_equipamento, fotos_serie, ...x }) => x),
      ativos: d.ativos.map(({ fotos_equipamento, fotos_serie, ...a }) => a),
    };
  };

  // ---------- Resumo lateral e etapas ----------
  const hoje = new Date().toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo" });
  $("#r-hoje").textContent = hoje;
  const brData = iso => iso ? iso.split("-").reverse().join("/") : "—";
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const nomeAcessorio = x => x.tipo === "Outro" ? (x.descricao || "Outro") : (x.tipo || "Tipo não escolhido");

  function atualizarResumo() {
    const d = coletar(), c = d.colaborador;
    $("#r-tipo").textContent = d.tipo_termo === "devolucao" ? "Devolução de ativos" : "Entrega de ativos";
    const end = montarEndereco(c);
    $("#endereco-previa").textContent = end ? `No termo: ${end}` : "";
    $("#r-nome").textContent = c.nome || "—";
    $("#r-cpf").textContent = c.cpf || "—";
    $("#r-inicio").textContent = brData(c.data_inicio);
    $("#r-email").textContent = c.email || "e-mail do colaborador";
    if (d.responsavel_empresa) $("#r-empresa").textContent = d.responsavel_empresa;
    $("#r-qtd").textContent = `(${d.ativos.length})`;
    $("#r-qtd-acess").textContent = `(${d.acessorios.length})`;
    $("#r-ativos").innerHTML = d.ativos.map((a, i) =>
      `<li><b>${i + 1}. ${esc(a.tipo || "Tipo não escolhido")}</b>${a.marca_modelo ? " · " + esc(a.marca_modelo) : ""}` +
      `${a.patrimonio ? `<br><span class="hint">Patrimônio/série: ${esc(a.patrimonio)}</span>` : ""}</li>`).join("")
      || `<li class="vazio">Nenhum</li>`;
    $("#r-acessorios").innerHTML = d.acessorios.map((x, i) =>
      `<li><b>${i + 1}. ${esc(nomeAcessorio(x))}</b>${x.quantidade > 1 ? ` <span class="hint">× ${x.quantidade}</span>` : ""}` +
      `${x.marca_modelo ? " · " + esc(x.marca_modelo) : ""}</li>`).join("")
      || `<li class="vazio">Nenhum</li>`;

    const okColab = ["nome", "cpf", "rg", "cep", "logradouro", "numero", "cidade", "uf", "data_inicio", "email"].every(k => c[k]);
    const okItens = (d.ativos.length || d.acessorios.length)
      && d.ativos.every(a => a.tipo && a.marca_modelo && a.estado)
      && d.acessorios.every(x => x.tipo && x.estado && (x.tipo !== "Outro" || x.descricao));
    $('[data-etapa="colaborador"]').classList.toggle("ok", okColab);
    $('[data-etapa="ativos"]').classList.toggle("ok", !!okItens);
    const total = d.ativos.length + d.acessorios.length;
    $("#m-info").textContent = okColab && okItens
      ? `${c.nome} · ${total} item(ns)` : "Preencha os dados para gerar o termo";
  }
  form.addEventListener("input", atualizarResumo);
  form.addEventListener("change", atualizarResumo);

  // ---------- Validação no navegador ----------
  function cpfValido(cpf) {
    const d = cpf.replace(/\D/g, "");
    if (d.length !== 11 || /^(\d)\1+$/.test(d)) return false;
    for (const n of [9, 10]) {
      let s = 0;
      for (let i = 0; i < n; i++) s += +d[i] * (n + 1 - i);
      if ((s * 10 % 11) % 10 !== +d[n]) return false;
    }
    return true;
  }
  function validar() {
    $$(".invalido", form).forEach(el => el.classList.remove("invalido"));
    const erros = [];
    const marca = (el, msg) => { el.classList.add("invalido"); erros.push(msg); };
    const nomes = { nome: "Nome", cpf: "CPF", rg: "RG", cep: "CEP", logradouro: "Rua", numero: "Número",
                    cidade: "Cidade", uf: "UF", data_inicio: "Data de início", email: "E-mail" };
    for (const [id, nome] of Object.entries(nomes)) if (!$("#" + id).value.trim()) marca($("#" + id), `${nome} é obrigatório.`);
    if ($("#cpf").value && !cpfValido($("#cpf").value)) marca($("#cpf"), "CPF inválido.");
    if ($("#cep").value && $("#cep").value.replace(/\D/g, "").length !== 8) marca($("#cep"), "CEP deve ter 8 dígitos.");
    if ($("#email").value && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test($("#email").value.trim())) marca($("#email"), "E-mail inválido.");

    const ativos = $$("#ativos .ativo"), acessorios = $$("#acessorios .acessorio");
    if (!ativos.length && !acessorios.length) {
      $("#vazio-itens").classList.add("invalido");
      erros.push("Inclua ao menos um ativo ou um acessório.");
    }
    ativos.forEach((b, i) => {
      const n = i + 1;
      if (!$("[name=tipo]", b).value) marca($("[name=tipo]", b), `Ativo ${n}: escolha o tipo de ativo.`);
      const campoModelo = $("[name=marca_modelo]", b);
      if (!campoModelo.value.trim()) marca(campoModelo.hidden ? $("[name=modelo_lista]", b) : campoModelo,
                                           `Ativo ${n}: Marca/Modelo é obrigatório.`);
      if (!$("[name=estado]", b).value) marca($("[name=estado]", b), `Ativo ${n}: escolha o estado de conservação.`);
      $$(".ck-linha", b).forEach(l => {
        const v = ($("input:checked", l) || {}).value, rotulo = $(".ck-rotulo", l).textContent;
        if (!v) marca(l, `Ativo ${n}: marque o status de “${rotulo}”.`);
        else if ((v === "avaria" || v === "falha") && !$(".ck-obs", l).value.trim())
          marca($(".ck-obs", l), `Ativo ${n}: descreva o problema em “${rotulo}” (campo Observação).`);
      });
      if (erros.some(e => e.startsWith(`Ativo ${n}: `) && e.includes("“"))) $(".checklist", b).open = true;
    });
    acessorios.forEach((b, i) => {
      const n = i + 1, tipo = $("[name=tipo]", b).value, q = +$("[name=quantidade]", b).value;
      if (!tipo) marca($("[name=tipo]", b), `Acessório ${n}: escolha o tipo de acessório.`);
      if (tipo === "Outro" && !$("[name=descricao]", b).value.trim()) marca($("[name=descricao]", b), `Acessório ${n}: descreva qual é o acessório.`);
      if (!Number.isInteger(q) || q < 1 || q > 99) marca($("[name=quantidade]", b), `Acessório ${n}: quantidade deve ser de 1 a 99.`);
      if (!$("[name=estado]", b).value) marca($("[name=estado]", b), `Acessório ${n}: escolha o estado de conservação.`);
    });
    return erros;
  }
  // Depois da primeira tentativa, a lista de erros se atualiza enquanto a pessoa corrige.
  function revalidar() {
    if ($("#erros").style.display !== "block") return;
    const lista = validar();
    $("#erros ul").innerHTML = lista.map(e => `<li>${esc(e)}</li>`).join("");
    if (!lista.length) $("#erros").style.display = "none";
  }
  form.addEventListener("input", revalidar);
  form.addEventListener("change", revalidar);

  function mostrarErros(lista) {
    const box = $("#erros");
    $("ul", box).innerHTML = lista.map(e => `<li>${esc(e)}</li>`).join("");
    box.style.display = lista.length ? "block" : "none";
    if (lista.length) {
      const primeiro = $(".invalido", form);
      (primeiro || box).scrollIntoView({ behavior: "smooth", block: "center" });
      if (primeiro && primeiro.focus) primeiro.focus({ preventScroll: true });
    }
  }

  // ---------- Confirmação: ativos sem fotos ----------
  // Se algum ativo ou acessório não tiver nenhuma foto (equipamento nem série), pergunta antes de emitir.
  function confirmarSemFotos() {
    const semFotos = [["#ativos .ativo:not(.acessorio)", "Ativo"], ["#acessorios .acessorio", "Acessório"]]
      .flatMap(([sel, rotulo]) => $$(sel).map((b, i) => ({ b, nome: `${rotulo} ${i + 1}` })))
      .filter(({ b }) => !b._fotos.equipamento.length && !b._fotos.serie.length);
    if (!semFotos.length) return Promise.resolve(true);
    const dlg = $("#dlg-sem-fotos");
    const nomes = semFotos.map(({ b, nome }) => `${nome}${$("[name=tipo]", b).value ? ` (${$("[name=tipo]", b).value})` : ""}`);
    $("#sem-fotos-texto").textContent = semFotos.length === 1
      ? `${nomes[0]} está sem fotos anexadas.`
      : `${nomes.join(", ")} estão sem fotos anexadas.`;
    return new Promise(resolve => {
      dlg.returnValue = "nao";
      dlg.addEventListener("close", () => resolve(dlg.returnValue === "sim"), { once: true });
      dlg.showModal();
    });
  }

  // ---------- Envio ----------
  // 1º passo: o botão do formulário gera uma PRÉVIA (nada é salvo nem enviado).
  // O termo definitivo só é gerado quando a pessoa confirma no diálogo da prévia.
  form.addEventListener("submit", async ev => {
    ev.preventDefault();
    const erros = validar();
    if (erros.length) return mostrarErros(erros);
    if (!(await confirmarSemFotos())) return;
    const dados = coletar();
    const botoes = $$("button[type=submit]", form);
    botoes.forEach(b => { b.disabled = true; b.dataset.txt = b.textContent; b.textContent = "Montando a prévia…"; });
    let url;
    try {
      const r = await fetch("/api/previa", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(dados),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({ erros: ["Erro inesperado no servidor."] }));
        return mostrarErros(j.erros || [j.erro || "Não foi possível montar a pré-visualização."]);
      }
      url = URL.createObjectURL(await r.blob());
    } catch (e) {
      return mostrarErros(["Não foi possível falar com o servidor. Verifique se ele está rodando."]);
    } finally {
      botoes.forEach(b => { b.disabled = false; b.textContent = b.dataset.txt; });
    }
    mostrarErros([]);
    if (await abrirPrevia(url)) gerarDefinitivo(dados);
  });

  function abrirPrevia(url) {
    const dlg = $("#dlg-previa"), frame = $("#previa-frame");
    frame.src = url;
    return new Promise(resolve => {
      dlg.returnValue = "voltar";
      dlg.addEventListener("close", () => {
        frame.src = "about:blank";
        URL.revokeObjectURL(url);
        resolve(dlg.returnValue === "gerar");
      }, { once: true });
      dlg.showModal();
    });
  }

  // 2º passo: gera o termo definitivo com exatamente os dados que foram pré-visualizados.
  async function gerarDefinitivo(dados) {
    const botoes = $$("button[type=submit]", form);
    botoes.forEach(b => { b.disabled = true; b.dataset.txt = b.textContent; b.textContent = "Gerando…"; });
    try {
      const r = await fetch("/api/gerar", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(dados),
      });
      const j = await r.json().catch(() => ({ erros: ["Erro inesperado no servidor."] }));
      if (!r.ok || !j.ok) return mostrarErros(j.erros || ["Não foi possível gerar o termo."]);
      mostrarErros([]);
      mostrarResultado(j);
    } catch (e) {
      mostrarErros(["Não foi possível falar com o servidor. Verifique se ele está rodando."]);
    } finally {
      botoes.forEach(b => { b.disabled = false; b.textContent = b.dataset.txt; });
    }
  }

  function mostrarResultado(j) {
    const nome = $("#nome").value.trim();
    form.style.display = "none";
    $("#etapas").style.display = "none";
    const tipo = tipoTermo() === "devolucao" ? "devolução" : "entrega";
    $("#res-texto").textContent = `Termo de ${tipo} de ${nome} gerado em ${hoje}. Também fica salvo em “Termos gerados”.`;
    $("#res-baixar").href = j.pdf_url + "?download=1";
    $("#res-preview").src = j.pdf_url;
    const d = j.d4sign || {};
    $("#res-d4").innerHTML = d.enviado
      ? `Enviado para assinatura na D4Sign: <b>${esc(d.signatarios.join(" e "))}</b>.`
      : d.erro ? `Falha no envio pela D4Sign: ${esc(d.erro)}. O PDF foi salvo normalmente.`
      : `<span class="badge">V2 · D4Sign</span> Envio automático ainda desativado. Quando estiver ativo, o termo irá para <b>${esc((d.signatarios || []).join(" e "))}</b>.`;
    $("#resultado").style.display = "block";
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  $("#btn-novo").addEventListener("click", () => {
    form.reset(); $("#ativos").innerHTML = ""; $("#acessorios").innerHTML = "";
    ultimoCep = ""; statusCep("Digite o CEP para preencher o endereço."); statusBusca(AJUDA_BUSCA); aplicarTextos(); addAtivo(false);
    atualizarResumo();  // o reset volta o responsável da Empresa para o padrão
    $("#resultado").style.display = "none"; $("#res-preview").src = "about:blank";
    form.style.display = ""; $("#etapas").style.display = "";
    atualizarResumo(); window.scrollTo({ top: 0 });
  });

  // ---------- Termo atualizado a partir do Controle de ativos (/?inventario=<id>) ----------
  // Preenche colaborador (M365) e os itens em posse; CPF, RG e o checklist continuam com quem gera o termo.
  async function carregarDoInventario(id) {
    statusBusca("Carregando os itens do Controle de ativos…");
    carregandoBusca(true);
    try {
      const r = await fetch(`/api/inventario/${encodeURIComponent(id)}/termo`);
      const j = await r.json().catch(() => ({}));
      if (r.status === 403) return statusBusca("Você não tem permissão para abrir os dados deste colaborador.", "aviso");
      if (!r.ok || !j.ok) return statusBusca(j.erro || "Não foi possível carregar os itens do Controle de ativos.", "aviso");
      $("#ativos").innerHTML = ""; $("#acessorios").innerHTML = "";
      for (const a of j.ativos) {
        addAtivo(false);
        const b = $$("#ativos .ativo").pop(), sel = $("[name=modelo_lista]", b), campo = $("[name=marca_modelo]", b);
        $("[name=tipo]", b).value = a.tipo;
        $("[name=tipo]", b).dispatchEvent(new Event("change"));  // checklist sugerido e lista de modelos
        if (!sel.hidden) {
          const naLista = [...sel.options].some(o => o.value === a.marca_modelo);
          sel.value = naLista ? a.marca_modelo : OUTRO_MODELO;
          campo.hidden = naLista;
        }
        campo.value = a.marca_modelo;
        $("[name=patrimonio]", b).value = a.patrimonio;
        $("[name=estado]", b).value = a.estado;
      }
      for (const x of j.acessorios) {
        addAcessorio(false);
        const b = $$("#acessorios .acessorio").pop();
        $("[name=tipo]", b).value = x.tipo;
        $("[name=tipo]", b).dispatchEvent(new Event("change"));
        for (const k of ["descricao", "quantidade", "marca_modelo", "patrimonio", "estado", "obs"]) $(`[name=${k}]`, b).value = x[k] ?? "";
      }
      renumerar();
      preencherColaborador(j.colaborador);
      const aviso = document.createElement("div");
      aviso.className = "aviso-inventario";
      aviso.textContent = `Termo atualizado de ${j.colaborador.nome} com ${j.ativos.length + j.acessorios.length} item(ns) do Controle de ativos. ` +
                          "Digite CPF e RG e confira o estado e o checklist de cada ativo antes de gerar.";
      $("#erros").before(aviso);
    } catch {
      statusBusca("Não foi possível falar com o servidor para carregar os itens.", "aviso");
    } finally {
      carregandoBusca(false);
    }
  }

  addAtivo(false);
  const doInventario = new URLSearchParams(location.search).get("inventario");
  if (/^[0-9a-fA-F-]{36}$/.test(doInventario || "")) carregarDoInventario(doInventario);
})();
