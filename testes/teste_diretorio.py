"""Testa a busca de colaboradores no Microsoft 365 com respostas simuladas (não acessa a Microsoft nem a BrasilAPI).

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_diretorio.py
"""
import os, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, cep, diretorio
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

sep = diretorio.separar_endereco
ok(sep("Rua das Acácias, 250") == ("Rua das Acácias", "250", ""), "rua, número")
ok(sep("Av. Brasil, nº 10 - Apto 2") == ("Av. Brasil", "10", "Apto 2"), "nº e complemento com hífen")
ok(sep("Rua 7 de Setembro, 100, Bloco B") == ("Rua 7 de Setembro", "100", "Bloco B"), "número no nome da rua")
ok(sep("Rua das Flores, s/n") == ("Rua das Flores", "S/N", ""), "sem número")
ok(sep("Rua das Flores 45") == ("Rua das Flores", "45", ""), "sem vírgula, número no final")
ok(sep("") == ("", "", ""), "vazio")
ok(sep("Avenida Brasil, 1500, Apto 302, Bloco 2") == ("Avenida Brasil", "1500", "Apto 302, Bloco 2"),
   "apto e bloco vão juntos para o complemento")
ok(sep("Rua das Flores 123 Apto 4") == ("Rua das Flores", "123", "Apto 4"), "sem vírgula: apto não vira o número")
ok(sep("Rua das Flores nº 123, Apto 4") == ("Rua das Flores", "123", "Apto 4"), "nº colado na rua, complemento após vírgula")
ok(sep("Av. Brasil 1500 - Bloco B Apto 12") == ("Av. Brasil", "1500", "Bloco B Apto 12"), "sem vírgula, com hífen")
ok(sep("Rua 7 de Setembro 100") == ("Rua 7 de Setembro", "100", ""), "sem vírgula, número no nome da rua")
ok(sep("Rua Nova, Casa 2") == ("Rua Nova", "", "Casa 2"), "sem número: o resto vai para o complemento")
ok(diretorio._uf("São Paulo") == "SP" and diretorio._uf("mg") == "MG" and diretorio._uf("") == "", "UF por extenso ou sigla")
ok(diretorio._telefone({"mobilePhone": "11999990000"}) == "(11) 99999-0000", "celular formatado")
ok(diretorio._telefone({"mobilePhone": None, "businessPhones": ["+55 11 3711-0000"]}) == "(11) 3711-0000", "telefone fixo com +55")

USUARIO = {"id": "00000000-0000-0000-0000-000000000001", "displayName": "Carlos | Empresa Exemplo",
           "givenName": "Carlos", "surname": "Pereira Lima", "mail": "carlos.lima@empresa.com.br",
           "mobilePhone": "11999990000", "businessPhones": [], "streetAddress": "Rua das Acácias, 250",
           "city": "Cidade", "state": None, "postalCode": "01001-000", "employeeHireDate": "2020-01-15T00:00:00Z"}
chamadas = []
def get_falso(caminho, params):
    chamadas.append((caminho, params))
    return {"value": [USUARIO]} if caminho == "/users" else USUARIO
diretorio._get = get_falso
cep.consultar = lambda d: {"cep": "01001-000", "logradouro": "Rua X", "bairro": "Jardim Teste", "cidade": "Cidade", "uf": "SP"}

tmp = tempfile.mkdtemp()
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/
ok(m.app.test_client().get("/api/colaboradores?busca=leo").status_code == 401, "sem login: 401")
email = next(iter(acesso.USUARIOS))
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as s:
    s.update(usuario=email, versao=acesso.versao(email))

r = c.get("/api/colaboradores?busca=le\"o").json
ok(r["colaboradores"] == [{"id": USUARIO["id"], "nome": "Carlos Pereira Lima", "email": "carlos.lima@empresa.com.br"}],
   "busca devolve nome completo (sem o “| Empresa Exemplo”) e e-mail")
ok(chamadas[-1][1]["$search"].count('"') == 8, "aspas digitadas não quebram o $search")
n = len(chamadas)
ok(c.get("/api/colaboradores?busca=l").json["colaboradores"] == [] and len(chamadas) == n, "menos de 2 letras não consulta")

r = c.get(f"/api/colaboradores/{USUARIO['id']}").json
ok(r["ok"] and r["nome"] == "Carlos Pereira Lima" and r["telefone"] == "(11) 99999-0000", "nome e telefone")
ok((r["logradouro"], r["numero"], r["bairro"], r["cidade"], r["uf"], r["cep"]) ==
   ("Rua das Acácias", "250", "Jardim Teste", "Cidade", "SP", "01001-000"),
   "rua do M365; bairro e UF completados pelo CEP")
ok(r["data_inicio"] == "2020-01-15", "início na empresa")
ok("cpf" not in r and "rg" not in r, "CPF e RG não vêm do diretório")
ok(c.get("/api/colaboradores/../../me").status_code == 404 and c.get("/api/colaboradores/abc").status_code == 404,
   "id inválido: 404")

SETOR = {**USUARIO, "id": "12345678-1234-1234-1234-123456789012", "mail": "Faturamento@empresa.com.br", "surname": None}
diretorio._get = lambda caminho, params: chamadas.append((caminho, params)) or {"value": [USUARIO, SETOR]}
lista = diretorio.listar_todos(atualizar=True)
ok("assignedLicenses/$count ne 0" in chamadas[-1][1]["$filter"], "lista completa: só contas com licença ativa")
ok([c["email"] for c in lista] == ["carlos.lima@empresa.com.br"], "contas de setor (faturamento@) ficam de fora")
os.environ["CONTAS_DEPARTAMENTO"] = "carlos.lima"
ok(diretorio.listar_todos(atualizar=True) == [], "CONTAS_DEPARTAMENTO do .env acrescenta setores")
del os.environ["CONTAS_DEPARTAMENTO"]

def get_negado(*_):
    raise diretorio.ErroDiretorio("O aplicativo não tem permissão para ler o diretório (User.Read.All).")
diretorio._get = get_negado
r = c.get("/api/colaboradores?busca=leo")
ok(r.status_code == 502 and "User.Read.All" in r.json["erro"], "sem permissão: mensagem clara")
print("Todos os testes passaram.")
