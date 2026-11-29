# Instalação no servidor interno (Linux)

Cenário: um servidor Ubuntu na rede da empresa roda a aplicação em Docker. O time acessa pelo navegador em
**https://termos.interno.empresa.com.br** (ou https://IP-DO-SERVIDOR), sem instalar nada além de um certificado.
Não há acesso de fora da empresa.

```
PCs do time ──HTTPS──▶ servidor Ubuntu ─┬─ Caddy (portas 80/443, certificado interno)
                                         └─ termo-ativos (porta 5000, só visível para o Caddy)
                                               └─ /srv/termo-ativos/saida  ──backup diário──▶ HD externo / NAS
```

Tempo estimado: 1 a 2 horas, com o Linux instalado do zero.

---

## 1. Instalar o Ubuntu Server 24.04 LTS

- Baixe em https://ubuntu.com/download/server e grave num pendrive (Rufus ou balenaEtcher).
- Na instalação:
  - **Rede:** use cabo.
  - **Disco:** "Use an entire disk". Sobre **criptografia (LUKS)**, veja o quadro abaixo.
  - **Perfil:** crie o seu usuário (ex.: `carlos`). Não use um usuário genérico compartilhado.
  - **SSH:** marque **Install OpenSSH server**.
  - **Snaps:** não marque nada (o Docker será instalado na etapa 5).

> **Recomendado: disco cifrado (LUKS) para o volume de `saida/`.** Protege os CPFs e RGs se o servidor ou o
> disco for roubado, enviado para conserto ou descartado. Duas formas:
>
> - **Disco inteiro** ("Encrypt the new Ubuntu installation with LUKS" na instalação). Mais simples, mas a
>   cada reinício alguém digita a senha no próprio servidor: depois de uma queda de energia, o site fica fora
>   do ar até alguém ir até ele.
> - **Volume só para os dados** (sugestão para voltar sozinho): um segundo disco ou partição cifrado com LUKS e
>   montado em `/srv/termo-ativos/saida`, destravado no boot pelo **TPM2** do servidor
>   (`sudo systemd-cryptenroll --tpm2-device=auto /dev/<partição>` e `tpm2-device=auto` no `/etc/crypttab`).
>   Protege o disco fora deste servidor; não protege contra quem levar o servidor inteiro ligado.
>   Guarde a senha de recuperação do LUKS no cofre de senhas da empresa.
>
> Sem criptografia, mantenha o servidor em sala trancada e, ao descartar a máquina, apague o disco
> (`sudo blkdiscard` ou destruição física).

## 2. IP fixo

No roteador ou firewall da rede, crie uma **reserva de DHCP** para o servidor (ex.: `192.168.1.50`).
Para descobrir o MAC e o IP atual, rode no servidor:

```bash
ip -br addr
```

## 3. Atualizações e fuso horário

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y unattended-upgrades
sudo dpkg-reconfigure -plow unattended-upgrades      # responda "Sim": correções de segurança automáticas
sudo timedatectl set-timezone America/Sao_Paulo
sudo reboot
```

## 4. Acesso por SSH só com chave e firewall

No **seu computador Windows** (PowerShell), crie uma chave (se ainda não tiver) e envie para o servidor:

```powershell
ssh-keygen -t ed25519
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh admin@192.168.1.50 "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

Teste `ssh admin@192.168.1.50`: deve entrar sem pedir a senha do usuário. Depois, **no servidor**:

```bash
sudo tee /etc/ssh/sshd_config.d/10-seguranca.conf >/dev/null <<'EOF'
PasswordAuthentication no
PermitRootLogin no
EOF
sudo systemctl restart ssh

# firewall: SSH (22) só da rede/PCs de quem administra; 80 e 443 para o time
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from 192.168.1.0/24 to any port 22 proto tcp   # troque pela faixa (ou IP) dos administradores
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose

# fail2ban: bloqueia por um tempo o IP que erra o login do SSH várias vezes
sudo apt install -y fail2ban
sudo tee /etc/fail2ban/jail.d/sshd.local >/dev/null <<'EOF'
[sshd]
enabled  = true
maxretry = 5
findtime = 10m
bantime  = 1h
EOF
sudo systemctl enable --now fail2ban
sudo fail2ban-client status sshd
```

> **Atenção:** o Docker publica as portas 80/443 direto no iptables, por cima do `ufw`. Isso é o que se quer
> para o Caddy; é também por isso que a aplicação (porta 5000) **não** tem `ports:` no `docker-compose.yml`.
> Não acrescente `ports:` a outros serviços sem pensar nisso.

Cada pessoa do time que for administrar o servidor ganha o próprio usuário (`sudo adduser nome`, mais a
chave dela em `/home/nome/.ssh/authorized_keys`).

## 5. Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER        # saia e entre de novo no SSH para valer
sudo systemctl enable docker         # sobe sozinho depois de reiniciar
docker compose version               # confere
```

> **O grupo `docker` equivale a root.** Quem está nele pode subir um container com o disco do servidor montado
> e ler ou alterar qualquer arquivo (termos, chaves, `/etc/sudoers`). Mantenha no grupo **apenas quem
> administra o servidor**, nunca usuários do sistema de termos nem contas de serviço. Confira de tempos em tempos:
>
> ```bash
> getent group docker                  # quem está no grupo
> sudo gpasswd -d NOME docker          # tira alguém do grupo
> ```

### 5.1 Usuário dedicado do aplicativo

O app roda com um usuário de sistema próprio, **sem shell e sem senha**, dono de `saida/` e `secrets/`
(pastas `700`, arquivos `600`). Nem o seu usuário de SSH lê os termos diretamente: o `./atualizar.sh` acerta o
dono e as permissões a cada atualização, e o backup roda como root.

```bash
sudo useradd --system --no-create-home --shell /usr/sbin/nologin termo-ativos
sudo apt install -y age        # criptografia dos backups (etapa 9)
```

Dentro do container o app também não tem capabilities do Linux nem como virar root (`cap_drop: ALL` e
`no-new-privileges` no `docker-compose.yml`). O sistema de arquivos do container é só leitura (`read_only: true`):
só `saida/` (volume) e o `/tmp` em memória (`tmpfs`, 512 MB, onde o LibreOffice monta o perfil temporário e a
prévia/geração do PDF acontece) aceitam gravação. O container também tem limites (`mem_limit`/`memswap_limit`
1,5 GB, `cpus` 2, `pids_limit` 512), comentados no `docker-compose.yml`; ajuste ali se o servidor for maior.
**Teste depois de cada atualização:** gere uma prévia e um termo na tela "Novo termo" e abra o PDF. Se falhar,
`docker compose logs termos` mostra o erro ("Read-only file system" = falta um `tmpfs`; "Killed" = memória).

## 6. Enviar a aplicação e os dados atuais

No **servidor**, crie a pasta (uma vez):

```bash
sudo mkdir -p /srv/termo-ativos && sudo chown $USER: /srv/termo-ativos
```

São dois passos separados, de propósito: o **código** (que nunca leva chaves nem dados) e, uma única vez,
os **dados**.

No **Windows**, na pasta da versão portátil:

```powershell
cd "<pasta>\termo-ativos-portatil\termo-ativos"
# 1) dados (UMA vez): primeiro veja o que iria, depois envie (pede que você digite ENVIAR)
powershell -ExecutionPolicy Bypass -File migrar_dados.ps1 -Servidor admin@192.168.1.50 -DryRun
powershell -ExecutionPolicy Bypass -File migrar_dados.ps1 -Servidor admin@192.168.1.50 -ComEnv
# 2) código
powershell -ExecutionPolicy Bypass -File publicar.ps1 -Servidor admin@192.168.1.50
```

- `migrar_dados.ps1` envia **todos os dados** de `saida\` (termos com CPF/RG, usuários e hashes de senha,
  inventário, estoque, comparativos e auditoria), menos a `chave_sessao`. No servidor eles ficam com pastas
  `700` e arquivos `600`. Se o servidor já tiver dados em `saida/`, **nada** é extraído.
- `-ComEnv` leva junto o `.env` (só se o servidor ainda não tiver um) e **recusa** se houver chave em claro
  nele. Chaves `dpapi:` vão, mas não abrem no Linux: grave-as em `secrets/` (etapa 7.1).
- `publicar.ps1` envia só código: `.env`, `secrets/` e `saida/` do servidor nunca são sobrescritos. Para
  conferir o pacote sem enviar: `publicar.ps1 -SoPacote C:\temp\codigo.tar.gz`.

> **Depois da migração, o servidor é o único lugar oficial dos dados.** Não gere mais termos na versão
> portátil, senão os registros ficam divididos entre as duas. Guarde a pasta portátil como cópia de segurança.

Na primeira vez o comando termina com **"ERRO: defina SITE_ENDERECO"** ou **"ERRO: falta a SECRET_KEY"**.
Isso é esperado, porque o `.env` do Windows ainda não tem as linhas do servidor e as chaves ainda não estão em
`secrets/`. Siga para a etapa 7.

## 7. Configurar o `.env` e subir

No **servidor**:

```bash
cd /srv/termo-ativos
nano .env
```

Confira estas linhas. Não escreva comentários na mesma linha do valor. **Chaves não ficam no `.env`**:
elas vão para `secrets/` no próximo passo.

```ini
SITE_ENDERECO=termos.interno.empresa.com.br, 192.168.1.50
SITE_URL_PUBLICA=https://termos.interno.empresa.com.br
EMAIL_SIMULADO=false
GRAPH_TENANT_ID=...
GRAPH_CLIENT_ID=...
GRAPH_SECRET_VENCE=AAAA-MM-DD
EMAIL_REMETENTE=suporte@empresa.com.br
```

- `SITE_ENDERECO`: o nome do DNS e o IP reservado na etapa 2.
- `SITE_URL_PUBLICA`: endereço oficial (com `https://`) usado nos links de convite e de troca de senha.
  **Obrigatório**: sem ele o sistema não sobe.
- `COOKIE_SEGURO` e `MODO_PRODUCAO` já vêm `true` no `docker-compose.yml` (o site é só HTTPS).
- Sem `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID` e o segredo do Graph, ninguém recebe o código do login.
- `GRAPH_SECRET_VENCE`: vencimento do segredo (o atual vence em **11/11/2028**). 30 dias antes, o site avisa.

### 7.1 Chaves em `secrets/`

Em produção, cada chave fica num arquivo próprio em `/srv/termo-ativos/secrets/` (pasta `700`, arquivos
`600`, dono = o usuário do app `termo-ativos`, acertado pelo `./atualizar.sh`; para mexer neles, use `sudo`).
O Docker monta esses arquivos em
`/run/secrets/` e o app lê pelo padrão `NOME_FILE` (ex.: `GROQ_API_KEY_FILE=/run/secrets/groq_api_key`).
Nada disso entra na imagem, no git, nos pacotes nem em `saida/`.

| Arquivo em `secrets/` | Variável | Observação |
|---|---|---|
| `secret_key` | `SECRET_KEY` | **obrigatória**, 32+ caracteres; sem ela o sistema não sobe |
| `graph_client_secret` | `GRAPH_CLIENT_SECRET` | segredo do aplicativo no Entra ID |
| `groq_api_key` | `GROQ_API_KEY` | vazio = sem assistente de IA |
| `d4sign_token_api`, `d4sign_crypt_key` | `D4SIGN_TOKEN_API`, `D4SIGN_CRYPT_KEY` | vazios enquanto a D4Sign não for ativada |
| `d4sign_hmac_secret`, `d4sign_webhook_segredo` | `D4SIGN_HMAC_SECRET`, `D4SIGN_WEBHOOK_SEGREDO` | idem |

**Se o `.env` já tem as chaves em claro** (instalação anterior), mova-as com o script, que nunca mostra os
valores, guarda uma cópia do `.env` antes de mudar e pode rodar mais de uma vez sem efeito colateral:

```bash
cd /srv/termo-ativos
sudo python3 migrar_segredos.py --dry-run   # mostra o que faria (nomes e tamanhos, sem valores)
sudo python3 migrar_segredos.py             # pede "sim" e migra (o .env continua com o seu usuário)
./atualizar.sh                              # passa secrets/ para o usuário do app, 700/600
sudo ls -la secrets/                        # drwx------ e -rw------- termo-ativos em todos
rm .env.bak-*                               # depois de conferir que o site subiu
```

Sem `SECRET_KEY` em lugar nenhum, o script reaproveita a chave antiga (`saida/acesso/chave_sessao`, quem
estiver logado continua logado) ou gera uma nova. Para gerar uma à mão:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))" | sudo tee secrets/secret_key >/dev/null
./atualizar.sh                              # acerta dono e permissão (600)
```

**Chaves criptografadas no Windows (`dpapi:...`) não abrem no Linux.** Se o `.env` veio do Windows com
`dpapi:`, o script avisa e não mexe nessa linha: digite a chave em claro no arquivo de `secrets/`
(`sudo nano secrets/graph_client_secret`) e apague a linha do `.env`. Se sobrar alguma, o sistema recusa subir e
diz qual é.

Na subida, em produção, o sistema **recusa iniciar** (e diz o motivo em `docker compose logs termos`) se:
`SECRET_KEY` vazia ou curta; `.env` ou algum arquivo de `secrets/` com permissão mais aberta que `600`;
`COOKIE_SEGURO` diferente de `true`; `EMAIL_SIMULADO=true`; a mesma chave no `.env` e em `secrets/`;
`SITE_URL_PUBLICA` vazia ou sem `https://` (os links de convite e de senha nunca usam o cabeçalho Host);
`TRUSTED_PROXY` que não seja um IP.

### 7.2 Rede, IP real e proteção contra força bruta

- O Caddy tem IP fixo `172.31.250.10` numa rede só dos dois containers (`172.31.250.0/24`, no
  `docker-compose.yml`). Só ele pode informar ao app o IP real do usuário (`TRUSTED_PROXY`). Se essa faixa já
  existir na rede da empresa, troque-a nos três lugares indicados no `docker-compose.yml`.
- Limite por computador (IP), além do bloqueio por e-mail: login e código, 20 tentativas em 10 min;
  "esqueci a senha", 10 em 15 min; link de senha, 20 em 15 min; assistente de IA, 40 em 5 min. Acima disso, o
  site responde "Muitas tentativas deste computador" (HTTP 429) e registra uma vez na Auditoria.
- Bloqueio por e-mail: 5 senhas erradas **do mesmo computador** travam aquele e-mail só nele por 15 min (quem
  erra a senha de outra pessoa não tranca a vítima). 25 erros somados de vários computadores travam a conta
  para todos. Os dois casos aparecem na Auditoria como "Login bloqueado" (crítico). Quem já está logado não é
  afetado; redefinir a senha libera.
- O Caddy recusa envios acima de 85 MB e manda `Strict-Transport-Security` e `X-Content-Type-Options`.

> **Backup das chaves:** o `backup.sh` leva `.env` e `secrets/` num arquivo cifrado **separado** dos dados
> (etapa 9). Guarde também uma cópia das chaves no cofre de senhas da empresa.

Suba:

```bash
./atualizar.sh                      # a primeira vez demora alguns minutos (LibreOffice e fontes)
docker compose ps                   # os dois devem aparecer "running"; o termos fica "healthy"
```

Use sempre `./atualizar.sh`, não `docker compose up` direto: ele faz o app rodar com o usuário `termo-ativos`
(grava `APP_UID`/`APP_GID` no `.env`) e confere/corrige o dono e as permissões de `saida/` e `secrets/`
(pastas `700`, arquivos `600`), dizendo quantos itens corrigiu.

**Nome no DNS (opcional, recomendado):** no Centro de administração do Microsoft 365, em
**Configurações → Domínios → empresa.com.br → Registros DNS → Adicionar registro**, crie um registro do tipo
**A** com o nome `termos.interno` apontando para `192.168.1.50`. Sem isso, o time usa `https://192.168.1.50`.

## 8. Certificado nos computadores do time (uma vez por PC)

Copie o certificado raiz do Caddy para o seu Windows:

```bash
# no servidor
docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ~/empresa-termos-raiz.crt
```

```powershell
# no Windows
scp admin@192.168.1.50:~/empresa-termos-raiz.crt $env:USERPROFILE\Desktop\
```

Em cada computador do time, abra o PowerShell **como administrador** e rode:

```powershell
certutil -addstore -f Root "$env:USERPROFILE\Desktop\empresa-termos-raiz.crt"
```

Feche e abra o navegador. O cadeado deve aparecer sem aviso. Esse certificado só vale para os sites deste
servidor. Ele dura 10 anos e só muda se o volume `caddy_data` for apagado. Quando houver Intune, ele pode
ser distribuído por lá.

## 9. Backup diário (cifrado)

O `backup.sh` cifra tudo com [age](https://age-encryption.org) para uma **chave pública**: o servidor
consegue criar backups, mas **não consegue abri-los**. A chave privada fica fora do servidor. Cada execução gera
dois arquivos cifrados, cada um com o seu `.sha256`:

- `termos_AAAAMMDD_HHMMSS.tar.gz.age`: `saida/` (termos, usuários, inventário, auditoria);
- `segredos_AAAAMMDD_HHMMSS.tar.gz.age`: `.env` e `secrets/`, **separado** dos dados (pode ter outra chave).

Nada passa em claro pelo disco (`tar | age` direto). Os diários ficam **30 dias**; o primeiro de cada mês vira
`termos_mensal_AAAAMM.tar.gz.age` (e `segredos_mensal_...`) e fica **10 anos**.

### 9.1 Chaves do backup (uma vez, FORA do servidor)

Num computador de confiança (no Windows: `winget install FiloSottile.age`):

```powershell
age-keygen -o chave-backup-termos.txt         # chave PRIVADA: abre os backups dos termos
age-keygen -o chave-backup-segredos.txt       # opcional: outra chave só para o backup das chaves
```

- Guarde cada **chave privada** no cofre de senhas da empresa **e** numa cópia offline (pendrive no cofre
  físico). Sem ela, os backups não abrem: não há como recuperar.
- Leve ao servidor **só a chave pública** (a linha `age1...` que o `age-keygen` mostra como "Public key"):

```bash
cd /srv/termo-ativos
echo 'age1...chave pública dos termos...' > backup-destinatarios.txt
echo 'age1...chave pública das chaves...' > backup-destinatarios-segredos.txt   # opcional
```

Dá para pôr mais de uma chave pública por arquivo (uma por linha), por exemplo a sua e a da diretoria: qualquer
uma das privadas abre o backup. Sem `backup-destinatarios.txt`, o backup **não roda** (nunca faz backup em claro).

### 9.2 Agendar (cron do root) e liberar o backup antes de atualizar

O backup roda como **root**, então o script que o root executa não pode ficar numa pasta que o seu usuário edita
(`/srv/termo-ativos` é sua). Instale uma cópia em `/usr/local/sbin/termo-ativos-backup`, dono root, modo `755`:

```bash
sudo install -o root -g root -m 755 /srv/termo-ativos/backup.sh /usr/local/sbin/termo-ativos-backup
ls -l /usr/local/sbin/termo-ativos-backup   # deve mostrar: -rwxr-xr-x 1 root root
ls -ld /usr/local/sbin                      # deve ser: drwxr-xr-x root root (o seu usuário não grava ali)
```

Instalado, ele faz o backup de `/srv/termo-ativos` (outra pasta: `TERMO_ATIVOS_PASTA=/outra/pasta` na linha do
cron). Conecte um **HD externo** ao servidor (ou monte uma pasta do NAS), por exemplo em `/mnt/backup`, e teste:

```bash
sudo termo-ativos-backup /mnt/backup/termo-ativos
```

Agende como **root** (os dados são do usuário do app, com permissão `600`):

```bash
sudo crontab -e
# acrescente (com destinatários separados para as chaves, se criou a segunda chave):
0 2 * * * BACKUP_DESTINATARIOS_SEGREDOS=/srv/termo-ativos/backup-destinatarios-segredos.txt /usr/local/sbin/termo-ativos-backup /mnt/backup/termo-ativos >> /var/log/termo-ativos-backup.log 2>&1
```

O `publicar.ps1` faz um backup cifrado **antes** de cada atualização e **para** se ele falhar. Para isso, libere
sem senha só a cópia instalada para o seu usuário (o comando substitui a regra antiga, que apontava para
`/srv/termo-ativos/backup.sh`):

```bash
echo "$USER ALL=(root) NOPASSWD: /usr/local/sbin/termo-ativos-backup" | sudo tee /etc/sudoers.d/termo-ativos-backup
sudo chmod 440 /etc/sudoers.d/termo-ativos-backup && sudo visudo -c
sudo -l | grep termo-ativos-backup   # confere: só /usr/local/sbin/termo-ativos-backup, sem /srv/termo-ativos/backup.sh
```

**Servidor que já usava a regra antiga:** rode os três blocos acima (instalar, `crontab -e` trocando o caminho,
sudoers). Até lá o `publicar.ps1` continua usando `/srv/termo-ativos/backup.sh` e avisa que falta instalar.

**Quando o `backup.sh` mudar numa atualização**, a cópia instalada **não** muda sozinha (de propósito: quem
edita `/srv/termo-ativos` não altera o que roda como root). O `./atualizar.sh` avisa quando as duas estão
diferentes; confira a diferença e reinstale:

```bash
diff /usr/local/sbin/termo-ativos-backup /srv/termo-ativos/backup.sh
sudo install -o root -g root -m 755 /srv/termo-ativos/backup.sh /usr/local/sbin/termo-ativos-backup
```

(Rodado como root, `sudo ./atualizar.sh` reinstala sozinho. O próprio backup também avisa no log do cron.)

> O grupo `docker` continua equivalendo a root: quem está nele consegue rodar um container com o disco do
> servidor montado e passar por cima de tudo isso. Mantenha no grupo **só quem administra o servidor** (etapa 5).

### 9.3 Backups antigos, de antes da criptografia

Backups `termos_*.tar.gz` (sem `.age`) da versão anterior estão **em claro e com o `.env` dentro**. O
`backup.sh` continua apagando os diários com mais de 30 dias, mas **não apaga os mensais**, e avisa enquanto
existirem. Decida com o DPO (seção 11) se eles devem ser cifrados (`age -R backup-destinatarios.txt -o
arquivo.tar.gz.age arquivo.tar.gz`, conferir e apagar o original) ou apagados.

### 9.4 Teste de restauração (todo mês)

Num computador que tenha a chave privada (de preferência não o servidor), copie um backup e o `.sha256` e rode:

```bash
./restaurar.sh termos_20261113_020000.tar.gz.age chave-backup-termos.txt /tmp/teste-restauracao
```

O `restaurar.sh` confere o checksum (recusa arquivo alterado), abre só numa pasta **nova ou vazia** (nunca
sobrescreve) e mostra quantos arquivos voltaram. Confira se há termos recentes e apague a pasta de teste
depois. Restauração real: veja "Restaurar um backup" no "Dia a dia".

> Sem um destino fora do disco do servidor, use `/srv/backups` provisoriamente. Isso não protege contra
> falha do disco, e o servidor é antigo. Resolva esse ponto nas primeiras semanas.

## 10. Conferir antes de liberar para o time

- [ ] Abrir o endereço num PC do time: cadeado sem aviso e tela de login
- [ ] **Primeiro acesso** com cada um dos 4 e-mails: o código chega de suporte@empresa.com.br
- [ ] Gerar um termo de teste e comparar o PDF com um gerado no Windows (fontes e quebras de página)
- [ ] Gerar um comparativo e registrar uma liberação
- [ ] `sudo reboot` no servidor: depois de 1 a 2 minutos, o site volta sozinho
- [ ] O backup da noite aparece no destino

## 11. Dados pessoais (LGPD): quem acessa, retenção e exclusão

> **Para revisão do DPO.** Os campos marcados com `[preencher]` são decisões jurídicas da empresa: este
> documento não define prazos legais. O que está descrito sem marcação é o que o sistema faz hoje.

### Que dados o sistema guarda

| Onde (`/srv/termo-ativos/saida/`) | Conteúdo | Dados pessoais |
|---|---|---|
| `Termo_*.pdf` e `Termo_*.json` | termos de entrega/devolução gerados | nome, CPF, RG, endereço, e-mail; situação da assinatura na D4Sign |
| `inventario/` (inclui `anexos/` e `estoque.json`) | ativos em posse, termos assinados fora do sistema, movimentos de estoque | nome, e-mail, setor; o anexo pode ter CPF/RG |
| `comparativos/` | comparação entrega x devolução e liberações | nome e itens do colaborador |
| `acesso/usuarios.json` | usuários do sistema | nome, e-mail, hash da senha, último acesso |
| `auditoria/` | registro encadeado de todas as ações | e-mail de quem fez, IP, navegador; CPF aparece mascarado |
| backups (`backup.sh`) | cópia de tudo acima | os mesmos |

### Quem acessa

- **Login**: só e-mails cadastrados na tela Usuários, com senha + código por e-mail.
- **PDF dos termos, termos anexados e exportações CSV**: administradores e quem tiver a permissão
  "Vê termos e dados pessoais" (tela Usuários). Usuário novo nasce **sem** ela. Cada abertura, cada
  exportação e cada tentativa recusada fica na Auditoria.
- **CPF, e-mail, telefone e endereço nas telas**: sem a mesma permissão, as listas de termos e comparativos
  mostram o CPF mascarado (`***.456.789-**`, sem busca por CPF e sem o e-mail do colaborador) e os dados
  do Microsoft 365 chegam sem telefone e endereço. Cada ocultação fica na Auditoria (acesso negado).
- **Auditoria**: os e-mails de `AUDITORIA_LEITORES`; se vazio, só administradores.
- **Servidor**: só quem tem usuário SSH (e o grupo `docker` equivale a administrador).
- Responsável pelo tratamento / encarregado (DPO): `[preencher]`
- Revisão periódica de quem tem a permissão "Vê termos e dados pessoais": a cada `[preencher]` meses, por `[preencher]`.

### Retenção

| Dado | Prazo de guarda | Base legal / justificativa | Após o prazo |
|---|---|---|---|
| Termos (PDF/JSON) e anexos | `[preencher]` após o desligamento do colaborador | `[preencher]` | `[preencher: excluir / anonimizar]` |
| Inventário e comparativos | `[preencher]` | `[preencher]` | `[preencher]` |
| Auditoria | `[preencher]` (a tela informa `AUDITORIA_RETENCAO_ANOS`, hoje 10 anos) | `[preencher]` | o sistema nunca apaga registros da auditoria por conta própria |
| Backups diários / mensais | 30 dias / 10 anos (`backup.sh`) | `[preencher]` | apagados automaticamente pelo `backup.sh` |
| Usuários inativos | `[preencher]` | `[preencher]` | hoje são só inativados (o histórico na auditoria depende deles) |

O sistema **não apaga nada por prazo sozinho**. Enquanto não houver rotina automática, a exclusão no fim do
prazo é manual (abaixo), feita por `[preencher: responsável]` a cada `[preencher]`.

### Como excluir (pedido do titular ou fim do prazo)

1. **Termo gerado:** na tela Termos, "Excluir" no termo; o sistema pede um código enviado ao e-mail de quem
   está excluindo, apaga o PDF e o JSON e registra a exclusão na Auditoria (quem, quando e um resumo do
   termo com CPF mascarado). **Termo assinado ou em assinatura na D4Sign não pode ser excluído pela tela**
   (é prova): `[preencher: procedimento para esses casos]`.
2. **Termo anexado no inventário:** "Desconsiderar" tira o anexo da conta do colaborador, mas o arquivo
   continua em `saida/inventario/anexos/`. Exclusão definitiva do arquivo hoje é manual no servidor
   (`[preencher: procedimento aprovado]`), registrando o pedido fora do sistema.
3. **Backups:** o dado excluído continua nos backups até eles vencerem (30 dias os diários; os mensais, até
   10 anos). `[preencher: aceitar até o vencimento ou procedimento de expurgo nos backups]`.
4. **Auditoria:** não é editável (é encadeada e selada). Os registros guardam o e-mail de quem operou e o
   CPF mascarado; `[preencher: posição do DPO sobre a guarda desses registros]`.
5. Prazo para atender o titular: `[preencher]`. Canal do titular: `[preencher]`.

---

## Dia a dia

**Publicar uma atualização do código** (no Windows, na pasta onde você edita o código):

```powershell
powershell -ExecutionPolicy Bypass -File publicar.ps1 -Servidor admin@192.168.1.50
```

O comando faz um backup cifrado no servidor (em `/srv/backups/termo-ativos-pre-atualizacao`; se ele falhar,
nada é atualizado), troca o código, reconstrói o container e mostra o status. Os termos (`saida/`), o `.env` e `secrets/` do
servidor não são tocados (o pacote não os contém e a extração os exclui).
O time só precisa recarregar a página (quem estiver logado continua logado).

| Tarefa | Comando (no servidor, em `/srv/termo-ativos`) |
|---|---|
| Reconstruir sem mudar o código | `./atualizar.sh` |
| Ver os logs | `docker compose logs -f termos` |
| Reiniciar | `docker compose restart` |
| Ver se está no ar | `docker compose ps` |
| Fazer backup agora | `sudo termo-ativos-backup /mnt/backup/termo-ativos` |
| Reinstalar o backup depois que o `backup.sh` mudar | `sudo install -o root -g root -m 755 backup.sh /usr/local/sbin/termo-ativos-backup` (etapa 9.2) |
| Conferir/corrigir permissões de `saida/` e `secrets/` | `./atualizar.sh` |
| Vulnerabilidades nas dependências (todo mês) | `./verificar_dependencias.sh` |
| Teste de restauração (todo mês, fora do servidor) | `./restaurar.sh <backup.age> <chave> /tmp/teste` (etapa 9.4) |
| Ver bloqueios de SSH | `sudo fail2ban-client status sshd` |

**Migrar para outro servidor** (este será descontinuado): repita as etapas 1 a 5 na máquina nova, copie a pasta
`/srv/termo-ativos` inteira (com `saida/`, `.env`, `secrets/` e `backup-destinatarios*.txt`:
`sudo rsync -a`), crie o usuário `termo-ativos` (etapa 5.1), rode `./atualizar.sh` e mude o registro DNS
para o novo IP. O certificado novo precisa ser instalado de novo nos PCs (etapa 8). Para evitar isso, copie
também o volume `caddy_data`.

**Restaurar um backup** (precisa da chave privada da etapa 9.1; nada é apagado, a pasta atual vira cópia):

```bash
cd /srv/termo-ativos
docker compose down
# 1) abre o backup numa pasta nova (confere o checksum; nunca sobrescreve)
sudo ./restaurar.sh /mnt/backup/termo-ativos/termos_AAAAMMDD_HHMMSS.tar.gz.age ~/chave-backup-termos.txt /srv/restauracao-AAAAMMDD
# 2) guarda a saida/ atual ao lado (não apaga) e põe a restaurada no lugar
sudo mv saida saida.antes-da-restauracao-AAAAMMDD
sudo mv /srv/restauracao-AAAAMMDD/saida saida
# 3) chaves, só se também se perderam: restaure o segredos_*.tar.gz.age do mesmo jeito e copie .env e secrets/
./atualizar.sh            # acerta dono e permissões (700/600) e sobe
shred -u ~/chave-backup-termos.txt   # a chave privada NÃO fica no servidor
```

Confira o site e a Auditoria (tela "Integridade"). Depois de alguns dias, decida o que fazer com
`saida.antes-da-restauracao-*` (ela tem dados pessoais).

**Limitação:** o webhook da D4Sign (avisos de "assinado") precisa de um endereço público e não funciona neste
cenário. O envio dos termos para assinatura funciona normalmente quando a D4Sign for ativada.
