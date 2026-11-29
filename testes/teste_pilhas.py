"""Testa o registro de troca de pilhas no Controle de ativos (Microsoft 365 simulado).

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_pilhas.py
"""
import os, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, diretorio, inventario
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

tmp = tempfile.mkdtemp()
inventario.PASTA = os.path.join(tmp, "inventario")
inventario.ARQUIVO = os.path.join(inventario.PASTA, "inventario.json")
m.SAIDA = tmp
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/

ANA = "11111111-1111-1111-1111-111111111111"
contas = [{"id": ANA, "nome": "Ana Souza", "email": "ana@empresa.com.br", "setor": "Financeiro", "cargo": "", "inicio": ""}]
diretorio.listar_todos = lambda atualizar=False: contas

email = next(iter(acesso.USUARIOS))
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as s:
    s.update(usuario=email, versao=acesso.versao(email))
post = lambda url, corpo: c.post(url, json=corpo, headers={"Origin": "http://localhost"})

ok("dlg-pilhas" in c.get("/controle-ativos").get_data(as_text=True), "tela tem a aba/diálogo de pilhas")
url = f"/api/inventario/{ANA}/pilhas"
ok(not post(url, {"tipo": "C", "quantidade": 2, "data": "2026-01-10"}).json["ok"], "tipo de pilha inválido recusado")
ok(not post(url, {"tipo": "AA", "quantidade": 0, "data": "2026-01-10"}).json["ok"], "quantidade zero recusada")
ok(not post(url, {"tipo": "AA", "quantidade": 2, "data": "2999-01-01"}).json["ok"], "data no futuro recusada")
ok(not post(url, {"tipo": "AA", "quantidade": 2}).json["ok"], "data obrigatória")
ok(post(url, {"tipo": "AA", "quantidade": "2", "data": "2026-01-10", "equipamento": "Mouse Logitech M170"}).json["ok"],
   "registra 2 pilhas AA")
ok(post(url, {"tipo": "AAA", "quantidade": 4, "data": "2026-02-10", "obs": "teclado sem fio"}).json["ok"],
   "registra 4 pilhas AAA")

d = c.get(f"/api/inventario/{ANA}").json
ok(len(d["pilhas"]) == 2 and d["pilhas"][0]["tipo"] == "AAA", "histórico com as duas trocas, mais recente primeiro")
ok(d["pilhas"][0]["rotulo"] == "Pilha AAA (palito)", "rótulo do tipo")
ok(any("Troca de pilhas" in e["texto"] for e in d["eventos"]), "fica nas alterações (auditoria)")
ok(d["nota"]["nota"] == 10, "não afeta a nota de cuidado")

pid = d["pilhas"][1]["id"]
ok(not post(f"{url}/{pid}/cancelar", {"motivo": ""}).json["ok"], "cancelar exige motivo")
ok(post(f"{url}/{pid}/cancelar", {"motivo": "lançado errado"}).json["ok"], "cancela registro")
ok(not post(f"{url}/{pid}/cancelar", {"motivo": "de novo"}).json["ok"], "não cancela duas vezes")
d = c.get(f"/api/inventario/{ANA}").json
ok(len(d["pilhas"]) == 2 and d["pilhas"][1].get("cancelado"), "cancelado continua no histórico")

csv = c.get("/inventario/exportar.csv?o=pilhas").get_data(as_text=True)
ok("Pilha AAA (palito)" in csv and "Pilha AA (normal)" not in csv, "CSV exporta só os registros válidos")
print("\nTodos os testes de pilhas passaram.")
