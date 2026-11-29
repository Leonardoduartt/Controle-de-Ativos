"""Testa o assistente de IA (Groq): balão só com a chave configurada, nada de dados pessoais no contexto,
formato da chamada à Groq (simulada, sem acessar a internet), novas tentativas, modelo reserva e limites.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_assistente.py
"""
import os, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
os.environ["GROQ_API_KEY"] = os.environ["IA_MODELO"] = os.environ["IA_MODELO_RESERVA"] = ""
import app as m, acesso, assistente
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

tmp = tempfile.mkdtemp()
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/
email = next(iter(acesso.USUARIOS))
os.environ["AUDITORIA_LEITORES"] = email  # sem a lista, só administradores veem a Auditoria
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as s:
    s.update(usuario=email, versao=acesso.versao(email))

pergunta = {"mensagens": [{"papel": "usuario", "texto": "Qual estado escolher?"}]}
ok("ia-balao" not in c.get("/").get_data(as_text=True), "sem chave: balão não aparece")
ok(c.post("/api/assistente", json=pergunta).status_code == 503, "sem chave: API responde 503")
ok(m.app.test_client().post("/api/assistente", json=pergunta).status_code == 401, "API exige login")

os.environ["GROQ_API_KEY"] = "chave-teste"
ok("ia-balao" in c.get("/").get_data(as_text=True), "com chave: balão aparece no formulário")

def resposta(texto, fim="stop"):
    return {"choices": [{"index": 0, "finish_reason": fim, "message": {"role": "assistant", "content": texto}}]}
sis = lambda kw: kw["messages"][0]["content"]  # instruções (mensagem "system")

chamadas, bloqueado = [], {"sim": False}
def falso_post(url, corpo, timeout=None):
    chamadas.append({"url": url, **corpo})
    if bloqueado["sim"]:  # resposta vazia
        return resposta("")
    return resposta("<think>pensando…</think>Resposta da Groq")
post_real, assistente._post = assistente._post, falso_post

contexto ={"tipo_termo": "entrega", "colaborador": {"nome": "Fulano", "cpf": "123.456.789-09"},
            "ativos": [{"tipo": "Notebook", "marca_modelo": "DELL Inspiron 15 3520", "patrimonio": "PAT-999",
                        "estado": "Bom", "checklist": {"fisico": {"tela": {"status": "avaria", "obs": "risco"}}}}],
            "acessorios": [{"tipo": "Mouse", "quantidade": 2, "estado": "Bom"}]}
r = c.post("/api/assistente", json={**pergunta, "contexto": contexto, "tela": "novo"})
ok(r.status_code == 200 and r.get_json()["resposta"] == "Resposta da Groq", "Groq responde (sem o raciocínio interno)")
kw = chamadas[-1]
ok(kw["url"] == "https://api.groq.com/openai/v1/chat/completions" and kw["model"] == "openai/gpt-oss-120b",
   "endpoint e modelo padrão")
ok(kw["reasoning_effort"] == "low" and kw["include_reasoning"] is False and kw["max_completion_tokens"] > 0
   and "max_tokens" not in kw, "gpt-oss: raciocínio curto, sem raciocínio na resposta, max_completion_tokens")
sistema = sis(kw)
ok("Anexo I" in sistema, "regras do formulário nas instruções")
ok("DELL Inspiron 15 3520" in sistema and "Tela/Display=avaria (risco)" in sistema and "Mouse" in sistema,
   "ativos, checklist e acessórios vão no contexto")
ok("Fulano" not in sistema and "123.456" not in sistema and "PAT-999" not in sistema,
   "nome, CPF e patrimônio NÃO vão para a IA")

os.environ["IA_MODELO"] = "qwen/qwen3.8-27b"
historico = [{"papel": "assistente", "texto": "Olá"}, {"papel": "usuario", "texto": "Oi"},
             {"papel": "assistente", "texto": "Em que ajudo?"}, {"papel": "usuario", "texto": "Como descrever avaria?"}]
c.post("/api/assistente", json={"mensagens": historico})
kw = chamadas[-1]
ok(kw["model"] == "qwen/qwen3.8-27b", "IA_MODELO troca o modelo")
ok([x["role"] for x in kw["messages"]] == ["system", "user", "assistant", "user"],
   "histórico começa pelo usuário (mensagem inicial do assistente descartada)")
ok("reasoning_effort" not in kw and "include_reasoning" not in kw, "parâmetros de raciocínio só nos modelos gpt-oss")

bloqueado["sim"] = True
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 400 and "não respondeu" in r.get_json()["erro"], "resposta vazia vira mensagem clara")
bloqueado["sim"] = False

ok(c.post("/api/assistente", json={"mensagens": [{"papel": "assistente", "texto": "x"}]}).status_code == 400,
   "sem pergunta do usuário: 400")

# ---- falhas passageiras: tenta de novo e depois usa o modelo reserva
import time as _time
_sleep, _time.sleep = _time.sleep, lambda s: None
os.environ["IA_MODELO"] = ""
def post_com_falhas(falhas):
    def f(url, corpo, timeout=None):
        chamadas.append({"url": url, **corpo})
        if falhas:
            raise falhas.pop(0)
        return resposta("Resposta após falha")
    return f
modelos_chamados = lambda: [x["model"] for x in chamadas]
P, R = "openai/gpt-oss-120b", "qwen/qwen3.8-27b"
assistente._uso.clear()
del chamadas[:]
assistente._post = post_com_falhas([assistente.ErroTemporario("503")])
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and r.get_json()["resposta"] == "Resposta após falha" and modelos_chamados() == [P, P],
   "503 da Groq: tenta de novo e responde")
del chamadas[:]
assistente._post = post_com_falhas([assistente.ErroTemporario("503"), assistente.ErroTemporario("503")])
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and modelos_chamados() == [P, P, R], "principal fora do ar: usa o modelo reserva")
del chamadas[:]
assistente._post = post_com_falhas([assistente.ModeloIndisponivel("404")])
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and modelos_chamados() == [P, R], "modelo inexistente: vai direto para o reserva")
del chamadas[:]
assistente._post = post_com_falhas([assistente.LimiteAtingido("429", 5)])
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and modelos_chamados() == [P, R],
   "limite atingido (429): não repete no mesmo modelo, vai para o reserva")
del chamadas[:]
esperou = []
_time.sleep = esperou.append
assistente._post = post_com_falhas([assistente.LimiteAtingido("429", 8), assistente.LimiteAtingido("429", 3)])
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and modelos_chamados() == [P, R, R] and esperou == [3],
   "os dois no limite: espera o menor retry-after e tenta de novo")
del chamadas[:], esperou[:]
assistente._post = post_com_falhas([assistente.LimiteAtingido("429", 8), assistente.LimiteAtingido("429", 1),
                                    assistente.LimiteAtingido("429", 2)])
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and modelos_chamados() == [P, R, R, R] and esperou == [1, 2],
   "retry-after curto demais: espera de novo, dentro do prazo")
del chamadas[:]
assistente._post = post_com_falhas([assistente.LimiteAtingido("Limite diário", 7200)] * 2)
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 502 and r.get_json()["erro"] == "Limite diário" and len(chamadas) == 2,
   "limite diário: não fica esperando, avisa na hora")
_time.sleep = lambda s: None
assistente._post = post_com_falhas([assistente.ErroTemporario("IA instável")] * 4)
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 502 and r.get_json()["erro"] == "IA instável", "todas as tentativas falham: erro claro em JSON")
_time.sleep = _sleep

# ---- respostas HTTP da Groq viram o erro certo (urlopen simulado)
import io, urllib.error
def http_erro(codigo, cabecalhos=None, corpo=b'{"error": {"message": "detalhe", "type": "x"}}'):
    return urllib.error.HTTPError("u", codigo, "erro", cabecalhos or {}, io.BytesIO(corpo))
import urllib.request as _ur
_urlopen = _ur.urlopen
for codigo, classe, cab in ((401, assistente.ErroAssistente, None), (404, assistente.ModeloIndisponivel, None),
                            (429, assistente.LimiteAtingido, {"retry-after": "12"}), (498, assistente.ErroTemporario, None),
                            (503, assistente.ErroTemporario, None)):
    def explode(*a, _c=codigo, _h=cab, **k): raise http_erro(_c, _h)
    _ur.urlopen = explode
    try:
        post_real(assistente.URL, {})
        ok(False, f"HTTP {codigo} deveria dar erro")
    except assistente.ErroAssistente as e:
        ok(type(e) is classe and (codigo != 429 or e.espera == 12.0), f"HTTP {codigo} -> {classe.__name__}")
_ur.urlopen = _urlopen
ok("diário" in assistente._msg_limite(7200) and "minuto" in assistente._msg_limite(30), "mensagem de limite por tempo")

# ---- erros de rede de baixo nível viram ErroTemporario (antes viravam erro 500 em HTML)
import http.client, urllib.request as _ur
_urlopen = _ur.urlopen
for exc in (http.client.RemoteDisconnected("fechou"), http.client.IncompleteRead(b""), ConnectionResetError("reset"),
            TimeoutError()):
    def explode(*a, _e=exc, **k): raise _e
    _ur.urlopen = explode
    try:
        post_real("https://exemplo.invalido", {})
        ok(False, f"{type(exc).__name__} deveria virar ErroTemporario")
    except assistente.ErroTemporario:
        ok(True, f"{type(exc).__name__} vira ErroTemporario")
_ur.urlopen = _urlopen

def resposta_max_tokens(url, corpo, timeout=None):
    return resposta("Começo da resposta", fim="length")
assistente._post = resposta_max_tokens
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 200 and "Resposta cortada" in r.get_json()["resposta"], "resposta cortada avisa o usuário")

def quebra(url, corpo, timeout=None): raise KeyError("inesperado")
assistente._post = quebra
r = c.post("/api/assistente", json=pergunta)
ok(r.status_code == 500 and r.is_json and "Erro inesperado" in r.get_json()["erro"], "erro inesperado volta em JSON")
assistente._post = falso_post
assistente._uso.clear()
codigos = [c.post("/api/assistente", json=pergunta).status_code for _ in range(assistente.LIMITE_POR_JANELA + 1)]
ok(codigos[-1] == 429 and codigos[-2] == 200, "limite de perguntas por usuário: 429")

# ---- balão em todas as telas, com perguntas e contexto de cada uma
assistente._uso.clear()
for rota, tela, sugestao in (("/", "novo", "Revise o checklist que preenchi"),
                             ("/termos", "termos", "O envio falhou. O que faço?"),
                             ("/comparar", "comparar", "O que deixa o resultado Pendente?")):
    html = c.get(rota).get_data(as_text=True)
    ok(f'data-tela="{tela}"' in html and sugestao in html, f"balão na tela {rota} com as perguntas dela")
ok("ia-balao" not in m.app.test_client().get("/login").get_data(as_text=True), "sem balão na tela de login")

saida = tempfile.mkdtemp()
os.makedirs(os.path.join(saida, "comparativos"))
m.SAIDA = saida
import json
registro = {"resultado": "Pendente", "colaborador": {"nome": "Fulano", "cpf": "123.456.789-09"},
            "contagem": {"pendencia": 1, "atencao": 0, "info": 0}, "gerado_em_br": "17/10/2026 10:00",
            "entrega": {"arquivo": "a.pdf", "data": "2026-01-01"}, "devolucao": {"arquivo": "b.pdf", "data": "2026-10-01"},
            "pontos": [{"nivel": "pendencia", "item": "Notebook · DELL · Patrimônio/série PAT-777",
                        "mensagem": "Avaria nova em Tela/Display.", "entrega": "OK", "devolucao": "Avaria"}],
            "ativos": [], "acessorios": []}
with open(os.path.join(saida, "comparativos", "20261017_100000_Fulano.json"), "w", encoding="utf-8") as f:
    json.dump(registro, f)
html = c.get("/comparativos/20261017_100000_Fulano").get_data(as_text=True)
ok('data-tela="comparativo"' in html and 'data-ref="20261017_100000_Fulano"' in html
   and "Explique as pendências deste comparativo" in html, "balão no comparativo com as perguntas dele")
c.post("/api/assistente", json={**pergunta, "tela": "comparativo", "ref": "20261017_100000_Fulano"})
sistema = sis(chamadas[-1])
ok('Tela de um comparativo' in sistema and "Avaria nova em Tela/Display" in sistema, "IA recebe os pontos do comparativo")
ok("Fulano" not in sistema and "123.456" not in sistema and "PAT-777" not in sistema,
   "comparativo: nome, CPF e patrimônio NÃO vão para a IA")
c.post("/api/assistente", json={**pergunta, "tela": "comparar"})
ok("Comparativos já feitos, por situação: {'Pendente': 1}" in sis(chamadas[-1]),
   "tela Comparar: IA recebe a contagem de comparativos")
c.post("/api/assistente", json={**pergunta, "tela": "termos"})
ok('Tela "Termos gerados"' in sis(chamadas[-1]), "tela Termos: descrição da tela")
c.post("/api/assistente", json={**pergunta, "tela": "<script>"})
ok("Tela do sistema de termos" in sis(chamadas[-1]), "tela desconhecida vira 'geral'")

# ---- Estoque: a IA lê saldo, movimentações e descartes (sem colaborador, patrimônio nem documentos)
import estoque, gerador, inventario
inventario.PASTA = os.path.join(tmp, "inventario")
inventario.ARQUIVO = os.path.join(inventario.PASTA, "inventario.json")
estoque.ASSINCRONO = False
os.environ["ESTOQUE_ALERTA_EMAILS"] = "ninguem@empresa.com.br"
import liberacao; liberacao.enviar_email = lambda *a: None
estoque.criar({"tipo": "Notebook", "marca_modelo": "DELL G15 5530", "saldo": 5, "ideal": 4, "local": "Armário TI"}, email)
estoque.criar({"tipo": "Mouse", "marca_modelo": "Logitech M90", "saldo": 0, "ideal": 3}, email)
L = next(l["id"] for l in estoque.ler()["linhas"] if l["marca_modelo"] == "DELL G15 5530")
estoque.entrega_posse({"id": "it1", "tipo": "Notebook", "marca_modelo": "DELL G15 5530", "quantidade": 1, "patrimonio": "PAT-321"},
                      "beltrana@empresa.com.br", "Beltrana Silva", email)
estoque.registrar_descarte({"linha_id": L, "quantidade": 1, "motivo": "depreciado", "patrimonio": "PAT-555", "ja_descartado": True,
                            "destino": "reciclagem", "local_descarte": "Recicla Cidade", "data_descarte": gerador.hoje().isoformat(),
                            "documento_empresa": "12.345.678/0001-90", "responsavel": "Joana Responsavel", "sanitizacao": "apagamento"}, email)
html = c.get("/estoque").get_data(as_text=True)
ok('data-tela="estoque"' in html and "O que preciso comprar agora?" in html, "balão no Estoque com as perguntas dele")
c.post("/api/assistente", json={**pergunta, "tela": "estoque", "contexto": {"aba": "movimentos", "busca": ""}})
sistema = sis(chamadas[-1])
ok('Tela "Estoque"' in sistema and "Aba aberta na tela: Movimentações" in sistema, "IA sabe a aba aberta")
ok("DELL G15 5530" in sistema and "Zerado" in sistema and "sugestão de compra" in sistema, "IA recebe o saldo e a situação de cada item")
ok("Entregue a [colaborador]" in sistema and "Separado para descarte" in sistema, "IA recebe as movimentações")
ok("Descartado" in sistema and "Recicla Cidade" in sistema and "Apagamento seguro" in sistema, "IA recebe os descartes")
ok(not any(x in sistema for x in ("Beltrana", "beltrana@", "PAT-321", "PAT-555", "12.345.678", "Joana", email)),
   "estoque: colaborador, e-mail, patrimônio, CNPJ e responsável NÃO vão para a IA")
c.post("/api/assistente", json={**pergunta, "tela": "estoque", "contexto": {"aba": "saldo", "busca": "logitech"}})
sistema = sis(chamadas[-1])
ok("Logitech M90" in sistema and "Aba Saldo (1 item(ns), filtrados pela busca" in sistema, "IA segue a busca da tela")

# ---- Auditoria: a IA lê o resumo com os filtros da tela (sem alvo, detalhes, IP nem e-mails de fora)
m.app.test_client().post("/login", data={"email": "intruso@gmail.com", "senha": "x"})
html = c.get("/auditoria").get_data(as_text=True)
ok('data-tela="auditoria"' in html and "Há algo suspeito ou crítico?" in html, "balão na Auditoria com as perguntas dela")
c.post("/api/assistente", json={**pergunta, "tela": "auditoria", "contexto": {"de": "", "ate": "", "categoria": "acesso"}})
sistema = sis(chamadas[-1])
ok('Tela "Auditoria"' in sistema and "Integridade: OK" in sistema and "categoria: Acesso e login" in sistema,
   "IA recebe integridade e os filtros da tela")
ok("Tentativa de login recusada" in sistema and "e-mail sem acesso ao sistema" in sistema
   and "tentativa(s) de login recusada(s)" in sistema, "IA vê as tentativas de login recusadas")
ok("intruso@" not in sistema and "127.0.0.1" not in sistema and "Mozilla" not in sistema, "auditoria: e-mail de fora, IP e navegador NÃO vão")
c.post("/api/assistente", json={**pergunta, "tela": "auditoria", "contexto": {"categoria": "estoque"}})
ok("categoria: Estoque" in sis(chamadas[-1]) and "Tentativa de login recusada" not in sis(chamadas[-1]), "filtro de categoria respeitado")
os.environ["AUDITORIA_LEITORES"] = "outra@empresa.com.br"
c.post("/api/assistente", json={**pergunta, "tela": "auditoria"})
ok("não tem acesso à auditoria" in sis(chamadas[-1]) and "Integridade: OK" not in sis(chamadas[-1]),
   "sem permissão (AUDITORIA_LEITORES): IA não recebe a auditoria")
os.environ["AUDITORIA_LEITORES"] = email
print("Todos os testes passaram.")
