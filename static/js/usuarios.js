// Tela Usuários (só administradores): incluir, editar, inativar/reativar e enviar link de senha.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const validade = JSON.parse($("#dados-validade").textContent);
  let usuarios = JSON.parse($("#dados-usuarios").textContent);
  let atual = null;

  const SITUACAO = {
    ativo: ["Ativo", "usr-ok"],
    sem_senha: ["Aguardando primeiro acesso", "usr-espera"],
    link: ["Link de senha enviado", "usr-espera"],
    inativo: ["Inativo", "usr-inativo"],
  };

  // ---------- desenho
  function desenhar() {
    const n = s => usuarios.filter(u => u.situacao === s).length;
    const kpi = (v, r, cls = "") => `<div class="kpi ${cls}"><span class="kpi-n">${v}</span><span class="kpi-r">${r}</span></div>`;
    $("#kpis").innerHTML = kpi(n("ativo"), "Ativos com senha")
      + kpi(n("sem_senha") + n("link"), "Aguardando primeiro acesso", n("sem_senha") + n("link") ? "kpi-atencao" : "")
      + kpi(n("inativo"), "Inativos")
      + kpi(usuarios.filter(u => u.ativo && u.perfil === "admin").length, "Administradores");

    $("#corpo").innerHTML = usuarios.map(u => {
      const [rot, cls] = SITUACAO[u.situacao];
      const detalhe = u.situacao === "link" ? `<br><span class="hint">${u.link_tipo === "convite" ? "Convite" : "Redefinição"} · vence ${esc(u.link_expira_br)}</span>`
        : u.situacao === "inativo" && u.inativado_br ? `<br><span class="hint">desde ${esc(u.inativado_br)}</span>` : "";
      const m365 = u.m365 === null ? `<span class="hint">não consultado</span>`
        : u.m365 ? `<span class="usr-pill usr-ok">Ativa</span>`
        : `<span class="usr-pill usr-alerta" title="Conta desativada ou sem licença no Microsoft 365">Não encontrada</span>`;
      const acoes = u.ativo
        ? `<button class="btn btn-sec btn-peq" data-acao="editar" data-email="${esc(u.email)}">Editar</button>
           <button class="btn btn-sec btn-peq" data-acao="senha" data-email="${esc(u.email)}">${u.senha ? "Redefinir senha" : "Enviar convite"}</button>
           ${u.eu ? "" : `<button class="btn btn-perigo btn-peq" data-acao="inativar" data-email="${esc(u.email)}">Inativar</button>`}`
        : `<button class="btn btn-sec btn-peq" data-acao="reativar" data-email="${esc(u.email)}">Reativar</button>`;
      return `<tr class="${u.ativo ? "" : "usr-linha-inativa"}">
        <td><b>${esc(u.nome)}</b>${u.eu ? ` <span class="usr-pill usr-eu">você</span>` : ""}<br><span class="hint">${esc(u.email)}</span></td>
        <td>${u.perfil === "admin" ? `<span class="usr-pill usr-admin">${esc(u.perfil_rotulo)}</span>` : esc(u.perfil_rotulo)}</td>
        <td><span class="usr-pill ${cls}">${rot}</span>${detalhe}</td>
        <td>${u.libera_comparativo ? "Sim" : "Não"}</td>
        <td>${u.perfil === "admin" ? "Sim (admin)" : (u.pode_ver_termos ? "Sim" : "Não")}</td>
        <td>${m365}</td>
        <td style="white-space:nowrap">${esc(u.ultimo_acesso_br) || "—"}</td>
        <td style="white-space:nowrap">${esc(u.alterada_br) || "—"}</td>
        <td class="usr-acoes"><div class="usr-acoes-grupo">${acoes}</div></td></tr>`;
    }).join("") || `<tr><td colspan="9" class="hint">Nenhum usuário.</td></tr>`;
  }

  // ---------- apoio
  const enc = e => encodeURIComponent(e);
  async function api(url, corpo) {
    let r;
    try {
      r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo || {}) });
    } catch { throw new Error("Não foi possível falar com o servidor."); }
    const j = await r.json().catch(() => ({}));
    if (r.status === 403) throw new Error("Apenas administradores podem gerenciar usuários.");
    if (!r.ok || !j.ok) throw new Error(j.erro || "Não foi possível concluir. Recarregue a página.");
    if (j.usuarios) { usuarios = j.usuarios; desenhar(); }
    return j;
  }
  function erroDlg(dlg, msg) { const a = $("[data-erro]", dlg); a.textContent = msg || ""; a.classList.toggle("visivel", !!msg); }
  function aviso(msg) { const a = $("#aviso"); a.textContent = msg || ""; a.hidden = !msg; if (msg) a.scrollIntoView({ block: "nearest" }); }
  function abrir(dlg) { erroDlg(dlg, ""); dlg.showModal(); }
  document.querySelectorAll("dialog [data-fechar]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
  function ligar(dlg, acao) {
    $("form", dlg).addEventListener("submit", async e => {
      e.preventDefault();
      const botao = $("button[type=submit]", dlg);
      erroDlg(dlg, ""); botao.disabled = true;
      try { const j = await acao(); dlg.close(); aviso(j && j.aviso); }
      catch (ex) { erroDlg(dlg, ex.message); }
      finally { botao.disabled = false; }
    });
  }

  // ---------- incluir / editar
  const dlgU = $("#dlg-usuario"), fU = $("form", dlgU);
  function abrirUsuario(u) {
    atual = u || null;
    $("#usr-titulo").textContent = u ? `Editar ${u.nome}` : "Incluir usuário";
    fU.nome.value = u ? u.nome : "";
    fU.email.value = u ? u.email : "";
    fU.email.readOnly = !!u;
    fU.perfil.value = u ? u.perfil : "usuario";
    fU.libera_comparativo.checked = u ? u.libera_comparativo : false;
    fU.pode_ver_termos.checked = u ? u.pode_ver_termos : false;  // usuário novo nasce sem acesso a dados pessoais
    $("#usr-convite-linha").hidden = !!u;
    $("#usr-email-dica").hidden = !!u;
    abrir(dlgU);
    (u ? fU.nome : fU.nome).focus();
  }
  $("#btn-incluir").addEventListener("click", () => abrirUsuario(null));
  ligar(dlgU, () => {
    const corpo = { nome: fU.nome.value, perfil: fU.perfil.value, libera_comparativo: fU.libera_comparativo.checked,
                    pode_ver_termos: fU.pode_ver_termos.checked };
    return atual ? api(`/api/usuarios/${enc(atual.email)}`, corpo)
                 : api("/api/usuarios", { ...corpo, email: fU.email.value, enviar_convite: fU.enviar_convite.checked });
  });

  // ---------- inativar / reativar
  const dlgI = $("#dlg-inativar");
  ligar(dlgI, () => api(`/api/usuarios/${enc(atual.email)}/ativo`, { ativo: false, motivo: $("#inativar-motivo").value }));

  // ---------- link de senha
  const dlgS = $("#dlg-senha");
  function abrirSenha(u) {
    atual = u;
    const convite = !u.senha;
    $("#senha-titulo").textContent = convite ? "Enviar convite" : "Redefinir senha";
    $("#senha-texto").innerHTML = convite
      ? `Enviar para <b>${esc(u.email)}</b> o link para criar a senha. Ele vale ${validade.convite} horas e serve uma vez.`
      : `Enviar para <b>${esc(u.email)}</b> o link para criar uma nova senha. Ele vale ${validade.redefinicao} horas e serve uma vez. Até ser usado, a senha atual continua valendo.`;
    $("#senha-bloquear-linha").hidden = convite || u.eu;
    $("#senha-bloquear").checked = false;
    abrir(dlgS);
  }
  ligar(dlgS, () => api(`/api/usuarios/${enc(atual.email)}/senha`, { bloquear: $("#senha-bloquear").checked }));

  $("#corpo").addEventListener("click", async e => {
    const b = e.target.closest("button[data-acao]");
    if (!b) return;
    const u = usuarios.find(x => x.email === b.dataset.email);
    if (!u) return;
    aviso("");
    if (b.dataset.acao === "editar") abrirUsuario(u);
    else if (b.dataset.acao === "senha") abrirSenha(u);
    else if (b.dataset.acao === "inativar") {
      atual = u;
      $("#inativar-quem").innerHTML = `<b>${esc(u.nome)}</b> · ${esc(u.email)}`;
      $("#inativar-motivo").value = "";
      abrir(dlgI);
    } else if (b.dataset.acao === "reativar") {
      b.disabled = true;
      try {
        await api(`/api/usuarios/${enc(u.email)}/ativo`, { ativo: true });
        aviso(`${u.nome} foi reativado. ${u.senha ? "A senha antiga volta a valer; se preferir, envie uma redefinição." : "Envie o convite para criar a senha."}`);
      } catch (ex) {
        const a = $("#erro-geral"); a.textContent = ex.message; a.classList.add("visivel");
      } finally { b.disabled = false; }
    }
  });

  desenhar();
})();
