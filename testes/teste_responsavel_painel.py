"""Testa o responsável da Empresa (testemunha: Marcos OU Paula) e os números do Painel de apresentação.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_responsavel_painel.py
"""
import os, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, d4sign, diretorio, gerador, inventario
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)
os.environ.pop("D4SIGN_RESPONSAVEIS_EMPRESA", None)  # testa o padrão do código, não o .env
os.environ["D4SIGN_ENABLED"] = "false"

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

# --- responsável da Empresa ---
ok(d4sign.responsaveis_empresa() == ["marcos@empresa.com.br", "paula@empresa.com.br"], "lista padrão: Marcos e Paula")
ok(d4sign.email_empresa() == "marcos@empresa.com.br", "Marcos é o padrão")
s = d4sign.signatarios("ana@x.com")
ok([x["email"] for x in s] == ["ana@x.com", "marcos@empresa.com.br"], "sem escolha: colaborador + Marcos")
s = d4sign.signatarios("ana@x.com", "PAULA@empresa.com.br")
ok([x["email"] for x in s] == ["ana@x.com", "paula@empresa.com.br"], "trocando para Paula: só ela")
ok(len(d4sign.signatarios("ana@x.com", "paula@empresa.com.br")) == 2, "nunca os dois juntos")
ok(d4sign.signatarios("a@x.com", "intruso@gmail.com")[1]["email"] == "marcos@empresa.com.br", "e-mail fora da lista é ignorado")

base = {"tipo_termo": "entrega", "colaborador": {"nome": "Ana", "cpf": "529.982.247-25", "rg": "1", "cep": "01001-000",
        "logradouro": "Rua A", "numero": "1", "cidade": "Cidade", "uf": "SP", "data_inicio": "2024-01-01",
        "email": "ana@x.com"}, "ativos": [], "acessorios": [{"tipo": "Mouse", "quantidade": 1, "estado": "Bom"}]}
msg = "Escolha um (e só um) responsável da Empresa para assinar como testemunha."
ok(msg not in m.validar({**base, "responsavel_empresa": "paula@empresa.com.br"})[0], "Paula aceita")
ok(msg in m.validar({**base, "responsavel_empresa": ["marcos@empresa.com.br", "paula@empresa.com.br"]})[0], "os dois juntos: recusado")
ok(msg in m.validar({**base, "responsavel_empresa": "outro@empresa.com.br"})[0], "fora da lista: recusado")

ok(m._responsavel_do_registro({"responsavel_empresa": "paula@empresa.com.br"}) == "paula@empresa.com.br", "registro novo guarda a escolha")
ok(m._responsavel_do_registro({"d4sign": {"signatarios": ["a@x.com", "paula@empresa.com.br"]}}) == "paula@empresa.com.br",
   "termo antigo continua com a Paula no reenvio")
ok(m._responsavel_do_registro({}) == "paula@empresa.com.br", "termo antigo sem pista: Paula (como era antes)")

# --- tela e painel ---
tmp = tempfile.mkdtemp()
inventario.PASTA = os.path.join(tmp, "inventario")
inventario.ARQUIVO = os.path.join(inventario.PASTA, "inventario.json")
m.SAIDA = tmp
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/
ANA = "11111111-1111-1111-1111-111111111111"
BIA = "22222222-2222-2222-2222-222222222222"
diretorio.listar_todos = lambda atualizar=False: [
    {"id": ANA, "nome": "Ana", "email": "ana@empresa.com.br", "setor": "Financeiro", "cargo": "", "inicio": ""},
    {"id": BIA, "nome": "Bia", "email": "bia@empresa.com.br", "setor": "Vendas", "cargo": "", "inicio": ""}]
email = next(iter(acesso.USUARIOS))
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as sess:
    sess.update(usuario=email, versao=acesso.versao(email))

html = c.get("/").get_data(as_text=True)
ok(html.count('name="responsavel_empresa"') == 2 and 'value="marcos@empresa.com.br" checked' in html,
   "formulário: dois botões de opção, Marcos marcado")
ok('data-aba="painel"' in c.get("/controle-ativos").get_data(as_text=True), "aba Painel na tela de controle")

post = lambda url, corpo: c.post(url, json=corpo, headers={"Origin": "http://localhost"})
ok(post(f"/api/inventario/{ANA}/itens", {"tipo": "Notebook", "marca_modelo": "Dell", "patrimonio": "P1",
                                          "estado": "Bom", "desde": "2025-01-10"}).json["ok"], "item incluído")
m._salvar_registro(os.path.join(tmp, "T1.json"), {
    "gerado_em": gerador.hoje().isoformat() + "T10:00:00-03:00", "email_colaborador": "ana@empresa.com.br",
    "pdf": "T1.pdf", "d4sign": {"status": "finalizado", "enviado": True},
    "dados": {"tipo_termo": "entrega", "ativos": [{"tipo": "Notebook", "patrimonio": "P1"}], "acessorios": []}})
a = c.get("/api/inventario").json["painel"]["apresentacao"]
ok(a["situacoes"] == {"em_dia": 1, "atencao": 0, "pendente": 1, "sem_ativos": 0}, "situações: Ana em dia, Bia pendente")
ok(a["pct_em_dia"] == 50, "percentual em dia")
ok(dict(a["assinatura"])["Assinado"] == 1, "termo assinado contado")
ok(len(a["meses"]) == 12 and a["termos_mes"]["entrega"][-1] == 1, "termo no mês atual")
ok(dict(a["pendencias"]).get("Itens em posse não informados") == 1, "pendência agrupada por tipo")
ok(a["setores"][0][0] == "Financeiro" and a["setores"][0][1]["em_dia"] == 1, "situação por setor")
print("Todos os testes passaram.")
