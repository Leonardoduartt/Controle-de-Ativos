// Assistente de IA (balão no canto direito de todas as telas): dúvidas conforme a tela aberta.
// Fala com /api/assistente enviando a tela (data-tela) e, no formulário, o que form.js expõe em
// window.contextoAssistente (sem dados pessoais). O resumo das outras telas é montado pelo servidor.
(() => {
  const $ = s => document.querySelector(s);
  const balao = $("#ia-abrir"), painel = $("#ia-painel"), msgs = $("#ia-msgs"), texto = $("#ia-texto");
  const BOAS_VINDAS = msgs.innerHTML;
  let historico = [], enviando = false;

  function abrir(sim) {
    painel.hidden = !sim;
    balao.hidden = sim;
    balao.setAttribute("aria-expanded", String(sim));
    if (sim) texto.focus(); else balao.focus();
  }
  balao.addEventListener("click", () => abrir(true));
  $("#ia-fechar").addEventListener("click", () => abrir(false));
  painel.addEventListener("keydown", e => { if (e.key === "Escape") abrir(false); });
  $("#ia-limpar").addEventListener("click", () => {
    if (enviando) return;
    historico = [];
    msgs.innerHTML = BOAS_VINDAS;
    $("#ia-sugestoes").hidden = false;
    texto.focus();
  });

  // Markdown básico das respostas (negrito, itálico, código, listas), sempre escapando o HTML antes.
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function formatar(t) {
    const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|\W)\*(?!\s)(.+?)\*(?=\W|$)/g, "$1<i>$2</i>")
                              .replace(/`([^`]+)`/g, "<code>$1</code>");
    let html = "", lista = null;
    for (const linha of t.split("\n")) {
      const item = linha.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/);
      const tipo = item ? (item[1] ? "ol" : "ul") : null;
      if (lista && tipo !== lista) { html += `</${lista}>`; lista = null; }
      if (item) {
        if (!lista) { html += `<${tipo}>`; lista = tipo; }
        html += `<li>${inline(item[2])}</li>`;
      } else if (linha.trim()) {
        html += `<p>${inline(linha.replace(/^#+\s*/, ""))}</p>`;
      }
    }
    return html + (lista ? `</${lista}>` : "");
  }

  function adicionar(classe, conteudo, html = false) {
    const div = document.createElement("div");
    div.className = "ia-msg " + classe;
    if (html) div.innerHTML = conteudo; else div.textContent = conteudo;
    msgs.appendChild(div);
    msgs.scrollTop = msgs.scrollHeight;
    return div;
  }

  // Mensagem quando o servidor não devolve JSON (erro antes de chegar ao assistente).
  const ERRO_POR_STATUS = {
    401: "Sua sessão expirou. Recarregue a página e entre de novo.",
    403: "O servidor recusou a pergunta. Recarregue a página e tente de novo.",
    413: "A conversa ficou grande demais. Clique em ↺ para começar uma nova.",
  };
  const PRAZO_MS = 120000;  // o servidor desiste em ~90 s; aqui damos uma folga

  // Erro com botão para repetir a mesma pergunta (sem precisar digitar de novo).
  function mostrarErro(msg, pergunta) {
    const div = adicionar("ia-erro", msg);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ia-repetir";
    btn.textContent = "Tentar de novo";
    btn.addEventListener("click", () => { if (!enviando) { div.remove(); enviar(pergunta, true); } });
    div.appendChild(btn);
  }

  function contextoAtual() {
    try { return window.contextoAssistente ? window.contextoAssistente() : null; }
    catch { return null; }  // falha ao ler o formulário não impede a pergunta
  }

  async function enviar(pergunta, repetindo = false) {
    pergunta = pergunta.trim();
    if (!pergunta || enviando) return;
    enviando = true;
    $("#ia-enviar").disabled = true;
    $("#ia-sugestoes").hidden = true;
    if (!repetindo) {
      texto.value = ""; ajustarAltura();
      adicionar("ia-usuario", pergunta);
    }
    historico.push({ papel: "usuario", texto: pergunta });
    const pensando = adicionar("ia-assistente ia-pensando", "<span></span><span></span><span></span>", true);
    const controle = new AbortController();
    const prazo = setTimeout(() => controle.abort(), PRAZO_MS);
    let erro = null;
    try {
      const r = await fetch("/api/assistente", {
        method: "POST", headers: { "Content-Type": "application/json" }, signal: controle.signal,
        body: JSON.stringify({ mensagens: historico, contexto: contextoAtual(), tela: painel.dataset.tela, ref: painel.dataset.ref }),
      });
      const j = await r.json().catch(() => null);
      if (r.ok && j && j.ok && j.resposta) {
        historico.push({ papel: "assistente", texto: j.resposta });
        adicionar("ia-assistente", formatar(j.resposta), true);
      } else {
        erro = (j && j.erro) || ERRO_POR_STATUS[r.status] ||
               `Não foi possível falar com o assistente agora (erro ${r.status}). Tente de novo.`;
      }
    } catch (e) {
      erro = e.name === "AbortError" ? "O assistente demorou demais para responder. Tente de novo."
                                     : "Não foi possível falar com o servidor. Confira a conexão e tente de novo.";
    } finally {
      clearTimeout(prazo);
      pensando.remove();
      if (erro) {
        historico.pop();  // a pergunta sem resposta não entra no histórico; pode ser repetida
        mostrarErro(erro, pergunta);
      }
      enviando = false;
      $("#ia-enviar").disabled = false;
      texto.focus();
    }
  }

  function ajustarAltura() { texto.style.height = "auto"; texto.style.height = Math.min(texto.scrollHeight, 120) + "px"; }
  texto.addEventListener("input", ajustarAltura);
  texto.addEventListener("keydown", e => {  // Enter envia; Shift+Enter quebra a linha
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); enviar(texto.value); }
  });
  $("#ia-form").addEventListener("submit", e => { e.preventDefault(); enviar(texto.value); });
  $("#ia-sugestoes").addEventListener("click", e => { if (e.target.matches("button")) enviar(e.target.textContent); });
})();
