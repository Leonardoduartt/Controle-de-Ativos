"""Prevenção de regressão: nenhuma chave em claro no repositório, a aplicação recusa subir em produção sem
SECRET_KEY, toda rota fora da lista pública exige login e o pacote gerado não leva itens proibidos.
Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_regressao.py
"""
import io, os, shutil, subprocess, sys, tarfile, tempfile, zipfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import procurar_segredos


def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)


# ---------------------------------------------------------------- 1) nenhuma chave em claro no repositório
problemas = procurar_segredos.procurar(proj, sem_git=not os.path.isdir(os.path.join(proj, ".git")))
for p in problemas:
    print("   ", p[0], p[1], p[2])  # arquivo, linha e regra; nunca o valor
ok(not problemas, "repositório sem chave em claro e sem arquivo proibido (.env, secrets/, saida/, .age...)")

falso = tempfile.mkdtemp()
plantados = {
    ".env": "SITE_ENDERECO=x\n",
    "secrets/secret_key": "qualquer\n",
    "saida/Termo_X.json": "{}",
    "saida.antes-da-restauracao-20261113/Termo_X.pdf": "x",
    "saida/acesso/usuarios.json": "{}",
    "backup.tar.gz.age": "age-encryption.org/v1",
    "config.py": 'GROQ = "gsk_' + "Q1w2E3r4T5y6U7i8O9p0" + '"\n',
    "notas.txt": "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n",
    "env.txt": "GRAPH_CLIENT_SECRET=" + "abc" + "8Q~" + "x" * 34 + "\n",
    "chave_backup.txt": "AGE-SECRET-KEY-1" + "QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L" * 2 + "\n",
    "dpapi.txt": "GROQ_API_KEY=dpapi:" + "QUJD" * 20 + "\n",
    "teste_ok.py": 'v = "gsk_' + "Q1w2E3r4T5y6U7i8O9p0" + '"  # segredo-falso\n',
    "saida/.gitkeep": "",
}
for rel, conteudo in plantados.items():
    os.makedirs(os.path.dirname(os.path.join(falso, rel)) or falso, exist_ok=True)
    with open(os.path.join(falso, rel), "w", encoding="utf-8") as f:
        f.write(conteudo)
achados = {(p[0], p[2]) for p in procurar_segredos.procurar(falso, sem_git=True)}
arquivos_achados = {a for a, _ in achados}
for rel in set(plantados) - {"teste_ok.py", "saida/.gitkeep"}:
    ok(rel in arquivos_achados, f"o varredor pega o plantado: {rel}")
ok("teste_ok.py" not in arquivos_achados, "linha com o marcador segredo-falso é ignorada")
ok("saida/.gitkeep" not in arquivos_achados, "saida/.gitkeep é permitido")
r = subprocess.run([sys.executable, os.path.join(proj, "procurar_segredos.py"), "--pasta", falso],
                   capture_output=True, text=True, encoding="utf-8")
ok(r.returncode == 1 and "Q1w2" not in r.stdout and "8Q~x" not in r.stdout, "linha de comando: sai com 1 e não mostra os valores")
shutil.rmtree(falso)
ok(os.path.isfile(os.path.join(proj, ".githooks", "pre-commit")) and os.path.isfile(os.path.join(proj, ".gitleaks.toml")),
   "pre-commit (.githooks) e configuração do gitleaks versionados")

# ---------------------------------------------------------------- 2) recusa subir em produção sem SECRET_KEY
base = {k: v for k, v in os.environ.items() if not k.endswith("_FILE")}
base.update(MODO_PRODUCAO="true", COOKIE_SEGURO="true", EMAIL_SIMULADO="false", PYTHONIOENCODING="utf-8",
            SITE_URL_PUBLICA="https://termos.exemplo", TRUSTED_PROXY="172.31.250.10",
            AUDITORIA_LEITORES="governanca@empresa.com.br")
for chave, caso in (("", "sem SECRET_KEY"), ("curta-123", "com SECRET_KEY curta")):
    r = subprocess.run([sys.executable, "-c", "import app"], cwd=proj, env={**base, "SECRET_KEY": chave},
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    ok(r.returncode == 1 and "não vai subir" in r.stdout + r.stderr and "SECRET_KEY" in r.stdout + r.stderr,
       f"produção {caso}: a aplicação recusa subir")
r = subprocess.run([sys.executable, "-c", "import app; print('SUBIU')"], cwd=proj,
                   env={**base, "SECRET_KEY": "k" * 48}, capture_output=True, text=True, encoding="utf-8", timeout=120)
ok(r.returncode == 0 and "SUBIU" in r.stdout, "produção bem configurada: a aplicação sobe")

# ---------------------------------------------------------------- 3) toda rota fora da lista pública exige login
import app as m, acesso, auditoria
import apoio; apoio.preparar(m.app)
tmp = tempfile.mkdtemp()
m.SAIDA = tmp
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
auditoria.PASTA = os.path.join(tmp, "auditoria")
PUBLICAS = {"static", "webhook_d4sign", "login", "login_codigo", "login_reenviar", "senha_esqueci",
            "senha_nova", "senha_reenviar", "senha_link"}
ok(m.ROTAS_PUBLICAS == PUBLICAS, "lista de rotas públicas não mudou (rota nova sem login exige revisão deste teste)")
c = m.app.test_client()
testadas = 0
for regra in m.app.url_map.iter_rules():
    if regra.endpoint in PUBLICAS:
        continue
    url = regra.rule
    for arg in regra.arguments:
        url = url.replace(f"<{arg}>", "x")
        for conv in ("path", "int", "string"):
            url = url.replace(f"<{conv}:{arg}>", "1" if conv == "int" else "x")
    for metodo in sorted(regra.methods - {"HEAD", "OPTIONS"}):
        r = c.open(url, method=metodo, json={} if metodo == "POST" else None)
        bloqueada = r.status_code == 401 if url.startswith("/api/") else (
            r.status_code == 302 and "/login" in (r.location or ""))
        testadas += 1
        if not bloqueada:
            ok(False, f"{metodo} {url} ({regra.endpoint}) sem login respondeu {r.status_code}")
ok(testadas > 50, f"{testadas} rotas/métodos protegidos: todas exigem login (401 na API, redireciona no site)")

# ---------------------------------------------------------------- 4) pacote gerado sem itens proibidos
PROIBIDOS_EXTRA = ("/.venv/", "/__pycache__/", "/.git/")


def proibido(nome):
    n = "/" + nome.replace("\\", "/").lstrip("./").removeprefix("termo-ativos/")
    if n.endswith(".pyc") or any(x in n + "/" for x in PROIBIDOS_EXTRA):
        return True
    return any(p.search(n.lstrip("/")) for _, p in procurar_segredos.PROIBIDOS)


ps = shutil.which("powershell") or shutil.which("pwsh")
if not ps:
    print("--  (sem PowerShell: o teste do pacote roda no Windows, onde empacotar.ps1/publicar.ps1 são usados)")
else:
    def gerar(pasta, destino_zip, destino_tar):
        subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(pasta, "empacotar.ps1"),
                        "-Destino", destino_zip], check=True, capture_output=True)
        subprocess.run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(pasta, "publicar.ps1"),
                        "-SoPacote", destino_tar], check=True, capture_output=True)
        with zipfile.ZipFile(destino_zip) as z:
            nomes_zip = [n for n in z.namelist() if not n.endswith("/")]
        with tarfile.open(destino_tar) as t:
            nomes_tar = [m_.name for m_ in t.getmembers() if m_.isfile()]
        return nomes_zip, nomes_tar

    saida_pkg = tempfile.mkdtemp()
    # a) pasta REAL do projeto (tem .env, saida/ com termos, .venv, __pycache__, chave_sessao...)
    z, t = gerar(proj, os.path.join(saida_pkg, "real.zip"), os.path.join(saida_pkg, "real.tar.gz"))
    ruins = [n for n in z + t if proibido(n)]
    ok(not ruins, f"pacotes da pasta real sem itens proibidos ({len(z)} no zip, {len(t)} no tar){': ' + str(ruins) if ruins else ''}")
    ok("termo-ativos/app.py" in z and "app.py" in t and "saida/.gitkeep" in t, "  e com o código (app.py, saida/.gitkeep)")
    # b) pasta falsa com todas as armadilhas
    arm = tempfile.mkdtemp()
    for f in ("empacotar.ps1", "publicar.ps1", "pacote.ps1", "app.py"):
        shutil.copy(os.path.join(proj, f), arm)
    for rel in (".env", ".env.bak-20261113", ".env.local", "secrets/secret_key", "saida/Termo_X.pdf",
                "saida/acesso/usuarios.json", "saida/acesso/chave_sessao", "saida.antes-da-restauracao-1/a.pdf",
                "saida-copia/a.json", ".venv/Lib/x.py", "__pycache__/a.pyc", "static/__pycache__/b.pyc",
                "x.pyc", "usuarios.json", "chave_sessao", "termos.tar.gz.age", "termos.tar.gz.age.sha256",
                "backup-destinatarios.txt", ".git/config", "saida/.gitkeep", ".env.example"):
        os.makedirs(os.path.dirname(os.path.join(arm, rel)) or arm, exist_ok=True)
        open(os.path.join(arm, rel), "w").close()
    z, t = gerar(arm, os.path.join(saida_pkg, "arm.zip"), os.path.join(saida_pkg, "arm.tar.gz"))
    ruins = [n for n in z + t if proibido(n)]
    ok(not ruins, f"pasta com todas as armadilhas: nenhuma entrou no pacote{': ' + str(ruins) if ruins else ''}")
    ok(sorted(t) == [".env.example", "app.py", "empacotar.ps1", "pacote.ps1", "publicar.ps1", "saida/.gitkeep"],
       "  só o código entrou: " + ", ".join(sorted(t)))
    shutil.rmtree(arm)
    shutil.rmtree(saida_pkg)
print("Todos os testes de regressão passaram.")
