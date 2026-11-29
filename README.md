# Sistema de Termos e Controle de Ativos de TI

Aplicação web que tira da planilha e do papel o controle de equipamentos de TI: gera o termo de responsabilidade em PDF, envia para assinatura eletrônica, compara a entrega com a devolução apontando avarias e itens faltantes, controla o estoque e registra cada ação numa auditoria à prova de adulteração.

**Projeto pessoal**, idealizado e desenvolvido do zero por [Leonardo Reis Duarte](https://www.linkedin.com/in/leonardo-duarte-418b9b107/) para resolver um gargalo real: o controle de ativos e a entrega e devolução de equipamentos. Diante dessa necessidade, o sistema foi adotado por uma empresa, onde está em uso. Desenvolvido com apoio de IA generativa.

**[▶ Assistir à demonstração (2 min, dados fictícios)](docs/demo.mp4)**

![Termo guiado com checklist por equipamento](docs/img/01-novo-termo-checklist.jpg)

## O problema

Na entrega de um notebook, monitor ou celular a um colaborador, o termo de responsabilidade era montado à mão, a assinatura dependia de papel e, na devolução, não havia como saber com segurança o que voltou, o que faltou e o que chegou avariado. O estoque e o histórico de cada equipamento ficavam espalhados em planilhas.

## O que o sistema faz

| | |
|---|---|
| **Termo guiado** | formulário em duas etapas, com checklist por tipo de equipamento e resumo que se atualiza enquanto você digita; dados do colaborador buscados no Microsoft 365 |
| **PDF e assinatura eletrônica** | preenche o modelo oficial em Word, converte para PDF e envia para assinatura (D4Sign), acompanhando o status |
| **Comparativo automático** | lê os termos de entrega e de devolução e aponta o que não voltou e as avarias novas; pendências exigem liberação justificada |
| **Controle de ativos** | quem está com cada equipamento, histórico de trocas, nota de cuidado e painel com indicadores |
| **Estoque** | saldo por modelo ajustado pelas entregas e devoluções, estoque ideal, alertas por e-mail e descarte com destino final |
| **Assistente de IA** | tira dúvidas em cada tela e sugere compras para o estoque, **sem receber dados pessoais** (LGPD) |
| **Auditoria** | registra tudo (logins, termos, assinaturas, alterações, exportações) em log encadeado por hash SHA-256, com selo diário e verificação de adulteração |
| **Acesso seguro** | login com senha + código de 6 dígitos por e-mail, permissões por usuário e limite de tentativas |

## Telas

| Comparativo de entrega e devolução | Painel do controle de ativos |
|---|---|
| ![Comparativo](docs/img/02-comparativo-entrega-devolucao.jpg) | ![Painel](docs/img/03-painel-controle-de-ativos.jpg) |
| **Assistente de IA no estoque** | **Auditoria** |
| ![Assistente de IA](docs/img/04-assistente-ia-estoque.jpg) | ![Auditoria](docs/img/05-auditoria.jpg) |

## Tecnologias

- **Back-end:** Python 3.11+ e Flask, sem banco de dados (arquivos JSON/JSONL)
- **Documentos:** python-docx para preencher o modelo Word e LibreOffice (headless) para gerar o PDF
- **Integrações:** Microsoft Graph (diretório do Microsoft 365 e envio de e-mail), D4Sign (assinatura eletrônica), Groq (IA generativa), BrasilAPI (CEP)
- **Front-end:** HTML, CSS e JavaScript puros
- **Infraestrutura:** Docker, Caddy (HTTPS), backup cifrado com age, chaves em Docker secrets
- **Qualidade e segurança:** 15 scripts de testes automatizados, verificação de segredos antes de cada commit (gitleaks), dependências com hash fixo e auditoria de vulnerabilidades (pip-audit)

Em números: cerca de 9.200 linhas de Python na aplicação e 2.400 em testes.

## Como rodar

Pré-requisitos: Python 3.11+ e LibreOffice. Copie `.env.example` para `.env`, coloque o seu modelo em `modelo/termo_responsabilidade.docx` (veja `modelo/LEIAME.md`) e rode `./iniciar.sh` (Linux/macOS) ou `iniciar_windows.bat` (Windows). Depois abra http://localhost:5000. Instalação em servidor com Docker: [SERVIDOR.md](SERVIDOR.md).

## Autor

**Leonardo Reis Duarte**, Analista de Sistemas em Franca/SP · [LinkedIn](https://www.linkedin.com/in/leonardo-duarte-418b9b107/) · [GitHub](https://github.com/Leonardoduartt) · reisleonardo264@gmail.com

---

# Documentação técnica

> **Versão pública (portfólio).** Esta cópia foi anonimizada para publicação: nomes, e-mails, domínio, endereço e CNPJ
> da empresa foram trocados por exemplos fictícios (`empresa.com.br`, “Empresa Exemplo”). **Não acompanham o repositório:**
> o modelo `.docx` do termo (papel timbrado com logo, cabeçalho e rodapé), as imagens da marca, a documentação interna,
> o `.env` com as chaves e a pasta `saida/` (PDFs gerados e dados de colaboradores e usuários).
> Para rodar, coloque o seu próprio modelo em `modelo/termo_responsabilidade.docx` (veja `modelo/LEIAME.md`)
> e copie `.env.example` para `.env`.

Aplicação web simples: você preenche os dados do novo colaborador e dos ativos entregues, e ela gera o **Termo de Uso, Guarda e Devolução de Equipamento** em PDF a partir do modelo oficial da empresa (`modelo/termo_responsabilidade.docx`).

É um site com a identidade visual da Empresa, feito para uso no navegador do computador e adaptável ao celular:

- **Novo termo:** formulário em duas etapas (colaborador e ativos) com resumo ao lado que se atualiza enquanto você digita. Ao gerar, o PDF aparece na própria página para conferir e baixar.
- **Termos gerados:** histórico com busca por nome, CPF ou patrimônio e link para cada PDF. Um termo errado pode ser excluído com motivo e código enviado por e-mail (termo assinado ou em assinatura não pode). A exclusão não tem volta e fica registrada na **Auditoria**.
- **Auditoria (governança):** registra sozinha tudo o que acontece no sistema: logins e tentativas recusadas, termos gerados e reenviados, assinaturas (D4Sign), comparativos e liberações, todas as alterações do Controle de ativos e do Estoque, exclusões, PDFs e anexos abertos, planilhas exportadas e o uso do assistente de IA. Cada registro guarda quem, quando, IP, navegador, sessão, alvo, resultado (sucesso/falha/negado) e criticidade. A tela tem filtros por período, categoria, pessoa, resultado e criticidade, além de indicadores, exportação em CSV e um **pacote de evidências** (.zip com os arquivos originais, selos, manifesto SHA-256 e o verificador `python verificar_auditoria.py verificar .`).
  - Os registros ficam em `saida/auditoria/auditoria-AAAA-MM.jsonl` (um arquivo por mês; o antigo `auditoria.jsonl` continua valendo). O sistema só acrescenta linhas, e cada registro leva o hash do anterior, então qualquer alteração é apontada na tela.
  - Todo dia às 00:05 o sistema emite um **selo** (`selos.jsonl`) com o número e o hash do último registro e manda uma cópia para `AUDITORIA_SELO_EMAILS`. O selo pega até quem reescreva o arquivo inteiro recalculando os hashes. Se a verificação encontrar adulteração, sai um e-mail de alerta.
  - CPF é mascarado. Senhas, códigos, fotos e arquivos nunca entram no log. Só veem a tela os e-mails de `AUDITORIA_LEITORES` (vazio = só administradores).
- **Estoque:** saldo por modelo, ajustado sozinho pelas entregas e devoluções (termos e Controle de ativos), com estoque ideal, alerta por e-mail (`ESTOQUE_ALERTA_EMAILS`) descarte de ativos depreciados com destino final e exclusão de item com motivo, código por e-mail e log de auditoria.
- No celular, o resumo vai para baixo do formulário e o botão “Gerar PDF” fica fixo no rodapé da tela.

Capturas de tela: veja o início deste README e a pasta [`docs/img`](docs/img).

**Stack:** Python 3.11+ com Flask, `python-docx` para preencher o Word e LibreOffice (modo headless) para converter em PDF. Sem banco de dados.

### Como rodar

Pré-requisitos: **Python 3.11+** e **LibreOffice** instalados.

- **Windows:** dê dois cliques em `iniciar_windows.bat`. Se o LibreOffice estiver fora do caminho padrão, copie `.env.example` para `.env` e preencha `SOFFICE_PATH`.
- **Linux/macOS:** `./iniciar.sh`
- **Docker** (já inclui o LibreOffice): `./atualizar.sh` (veja "Docker para o time" abaixo).

Depois abra http://localhost:5000.

**Modo desenvolvimento x produção:** sem `MODO_PRODUCAO=true` (uso local no Windows), o sistema só avisa do que
falta e gera sozinho uma chave de sessão em `saida/acesso/chave_sessao`. Com `MODO_PRODUCAO=true` (padrão no
Docker), ele **recusa subir** sem `SECRET_KEY` forte, com chave exposta, cookie sem `Secure`, `EMAIL_SIMULADO`
ligado ou sem `SITE_URL_PUBLICA` (veja "Segurança").

**Dependências:** `requirements.in` lista o que o código usa; `requirements.txt` é gerado a partir dele com
versões exatas e hashes (comando no topo do `requirements.in`) e é sempre instalado com
`pip install --require-hashes -r requirements.txt`. A imagem base do Docker e a do Caddy são fixadas por
digest. Para conferir vulnerabilidades conhecidas (pip-audit) e se o `requirements.txt` está em dia, rode
`./verificar_dependencias.sh` (precisa só do Docker), por exemplo uma vez por mês e antes de publicar.

### Docker para o time

O app roda **num único servidor Linux interno** e o time acessa pelo navegador em `https://termos.interno.empresa.com.br`. Assim todos veem os mesmos termos na hora. Não rode um container por pessoa: cada um teria a própria pasta `saida/` e os termos não seriam compartilhados.

**Instalação completa, passo a passo: [SERVIDOR.md](SERVIDOR.md).**

O `docker-compose.yml` sobe dois containers:

- **Caddy:** dá HTTPS com certificado interno.
- **A aplicação:** fica visível só para o Caddy.

Os dois reiniciam sozinhos com o servidor. Os termos ficam em `./saida`, que não muda nas atualizações e é copiada, **cifrada**, pelo `backup.sh`. As chaves ficam em `./secrets` (Docker secrets), fora do `.env`, da imagem e do git. O app roda com o usuário de sistema `termo-ativos` (sem shell), sem capabilities do Linux.

**Atualizações:** do Windows, `publicar.ps1 -Servidor usuario@servidor` envia só o código, faz um backup cifrado antes e roda o `./atualizar.sh` no servidor. Lá, `./atualizar.sh` recria a imagem, confere e corrige o dono e as permissões de `saida/` e `secrets/` (700/600) e reinicia em poucos segundos; quem estiver com o site aberto só precisa recarregar a página. Os termos, o `.env` e `secrets/` não são alterados.

Mantenha **uma instância só**: os códigos de liberação e as travas de gravação ficam na memória do processo.

### Login

Todo o site exige login. Só entram os e-mails listados em `acesso.py` (`USUARIOS`):

- ana.silva@empresa.com.br
- carlos.lima@empresa.com.br
- bruno.costa@empresa.com.br
- diego.santos@empresa.com.br

**Primeiro acesso ou esqueci a senha:** na tela de login, clique em **Primeiro acesso ou esqueci minha senha** e informe o e-mail. Um código de 6 dígitos chega de **suporte@empresa.com.br**. Com ele, a pessoa cria a senha (mínimo de 10 caracteres, com letras e números) e já entra no sistema. A tela responde igual para qualquer e-mail ("Se o e-mail tiver acesso ao sistema, enviamos um código"), para não revelar quem tem acesso; só o e-mail cadastrado e ativo recebe o código, e o pedido de um e-mail sem acesso continua na Auditoria (`senha_pedido_recusado`).

**Entrar:** e-mail e senha. Se estiverem corretos, um código chega por e-mail e só com ele o acesso é liberado. A sessão dura 8 horas.

Regras:

- O código vale 10 minutos, aceita 5 tentativas e só pode ser usado uma vez.
- Um novo código só pode ser pedido depois de 60 segundos.
- Depois de 5 senhas erradas seguidas do mesmo computador, o e-mail fica bloqueado **naquele computador** por 15 minutos (quem erra a senha de outra pessoa não a tranca). 25 erros somados de vários computadores bloqueiam a conta para todos. Quem já está logado não é afetado.
- Além disso, cada computador (IP) tem limite de tentativas no login, no código, no "esqueci a senha", no link de senha e no assistente de IA (resposta 429, "Muitas tentativas deste computador").
- Trocar a senha encerra as sessões abertas em outros navegadores.
- Cada termo gerado registra no `.json` quem o gerou (`gerado_por`).

As senhas ficam só com hash (scrypt) em `saida/acesso/usuarios.json`, que entra no mesmo volume e no mesmo backup cifrado dos termos. A chave de sessão é a `SECRET_KEY` (em produção, em `secrets/secret_key`; só no uso local ela é gerada em `saida/acesso/chave_sessao`). Os usuários são mantidos na tela **Usuários e acessos** (menu com o seu nome, só administradores): incluir (só e-mails @empresa.com.br, ou `DOMINIOS_USUARIOS`), editar nome, perfil (Administrador ou Usuário), a permissão de liberar comparativos e a permissão **"Vê termos e dados pessoais"** (abrir PDFs e termos anexados e exportar CSV; administrador sempre pode, usuário novo nasce sem ela; sem ela, as listas de termos e comparativos mostram o CPF mascarado, como `***.456.789-**`, sem busca por CPF e sem o e-mail do colaborador, e o preenchimento pelo Microsoft 365 traz nome e e-mail, mas não telefone e endereço; cada ocultação fica na Auditoria como acesso negado), inativar/reativar (inativo perde o acesso na hora; ninguém é apagado) e enviar por e-mail o link de convite (72 h) ou de redefinição de senha (24 h, com opção de bloquear a senha atual). O link usa `SITE_URL_PUBLICA` (obrigatória em produção; nunca o cabeçalho Host). Em **Minha conta e senha** cada pessoa troca a própria senha (as outras sessões caem) e vê os últimos acessos. Tudo vai para a Auditoria. `USUARIOS_INICIAIS` em `acesso.py` é só o ponto de partida. O e-mail é enviado pelo Microsoft Graph (veja "Envio de e-mail"). Em testes locais, `EMAIL_SIMULADO=true` mostra o código no console.

### Publicar como site

O servidor já usa o `waitress` (servidor de produção). Em qualquer opção:

- O login (veja "Login") já vem ligado, porque o termo contém CPF e RG. Na internet, use sempre HTTPS, `MODO_PRODUCAO=true` e `COOKIE_SEGURO=true`.
- **Faça backup diário e cifrado da pasta `saida/`** (`backup.sh`): é o único lugar onde ficam os termos (não há banco de dados).
- Prefira hospedagem no Brasil ou dentro da empresa (LGPD).

#### Opção 1: servidor interno (rede local), sem custo

1. Numa máquina Windows sempre ligada, defina `HOST=0.0.0.0` no `.env`.
2. Libere a porta no firewall (PowerShell como administrador):
   `New-NetFirewallRule -DisplayName "Termos Empresa" -Direction Inbound -LocalPort 5000 -Protocol TCP -Action Allow`
3. Faça o app iniciar com o Windows: instale como serviço com o [NSSM](https://nssm.cc) (`nssm install TermosEmpresa <pasta>\.venv\Scripts\python.exe app.py`, com o diretório de trabalho na pasta do projeto) ou use o Agendador de Tarefas com o gatilho "Ao iniciar o sistema".
4. Acesse por `http://IP-DA-MAQUINA:5000` (só dentro da rede ou VPN). Nesta opção o webhook da D4Sign não funciona, porque não há endereço público.

#### Opção 2 (recomendada): servidor interno + Cloudflare Tunnel

Endereço público com HTTPS sem abrir portas no roteador, e os dados continuam na empresa.

1. Siga a opção 1, mas mantenha `HOST=127.0.0.1` (só o túnel acessa o app).
2. Com o domínio `empresa.com.br` na Cloudflare (o plano gratuito basta), instale o `cloudflared` como serviço e crie um túnel `termos.empresa.com.br` apontando para `http://localhost:5000`.
3. Opcional: com o **Cloudflare Access**, exija login com e-mail @empresa.com.br. Nesse caso, libere o caminho `/webhook/d4sign/*` para a D4Sign conseguir entrar.
4. No `.env`, preencha `SITE_URL_PUBLICA=https://termos.empresa.com.br` e `D4SIGN_WEBHOOK_SEGREDO`.

#### Opção 3: nuvem com Docker

Para quando não há máquina sempre ligada. O `Dockerfile` já instala o LibreOffice e as fontes do modelo (Arial, Verdana e Carlito no lugar do Calibri). O `.dockerignore` impede que o `.env` e a pasta `saida/` entrem na imagem.

- Configure as variáveis do `.env` no painel do serviço, nunca dentro da imagem; as chaves de preferência como
  arquivos de segredo do serviço, apontados por `NOME_FILE` (ex.: `SECRET_KEY_FILE=/run/secrets/secret_key`).
- `MODO_PRODUCAO=true`, `SECRET_KEY` (32+ caracteres), `SITE_URL_PUBLICA=https://...` e `TRUSTED_PROXY` = IP do
  proxy do serviço (sem ele, o IP na auditoria é o do proxy).
- **Monte um volume persistente em `/app/saida`.** Sem ele, os termos se perdem a cada deploy.
- Rode uma instância só.

| Serviço | Volume persistente | Observação |
|---|---|---|
| Railway | sim | deploy direto do Dockerfile, simples |
| Fly.io | sim | tem região São Paulo (`gru`) |
| Render | só em plano pago | no plano grátis o disco é apagado |
| Azure App Service | sim (Azure Files) | bom se a Empresa já usa Microsoft 365 / Azure |
| VPS (Hostinger, DigitalOcean, Lightsail) | disco da VM | HTTPS via Caddy ou Nginx; mais manutenção |

Antes de publicar, gere um termo no Docker e compare com o PDF gerado no Windows (fontes e quebra de página).

### O que vai para cada campo do documento

| Formulário | Campo no termo |
|---|---|
| Nome | COLABORADOR (A) › **Nome:** |
| CPF (com máscara e validação dos dígitos) | **CPF:** |
| RG | **RG:** |
| Telefone (opcional, o modelo tem esse campo) | **Telefone:** |
| CEP | **CEP:** |
| Rua, Número, Complemento, Bairro, Cidade, UF (preenchidos pelo CEP via BrasilAPI) | **Endereço:** montado como “Rua X, Nº 10, Apto 2, Bairro, Cidade - UF” (o da seção do colaborador, não o da empresa) |
| Tipo de termo: Entrega / Devolução | Na devolução: item 1.1, “Estado de conservação no momento da devolução”, “CHECKLIST DE DEVOLUÇÃO”, “ACESSÓRIOS DEVOLVIDOS”/“Devolvido” e item 9.1. As demais cláusulas não mudam. |
| Data de início | **Data Início na empresa:** (dd/mm/aaaa) |
| Ativo: tipo (Notebook, Desktop, Monitor) | Cláusula 1.1 › **Equipamento:** |
| Ativo: Marca/Modelo, patrimônio/série, estado | **Marca/Modelo:**, **Número de patrimônio ou série:**, **Estado de conservação…:** |
| Acessório (botão “+ Acessórios”) | Cláusula 1.1 › bloco próprio **Acessório:** (+ marca, série e quantidade, se informados) |
| Checklist do ativo: 1. Condições físicas | Anexo I › 1, uma lista por ativo: OK / Avaria / Não se aplica + observação |
| Checklist do ativo: 2. Funcionalidade | Anexo I › 2, uma lista por ativo: OK (Sim) / Falha (Não) / Não se aplica + observação |
| Acessórios adicionados | Anexo I › 3. Acessórios entregues (Carregador, Cabo de energia, Mouse, Teclado; o resto em “Outros”) |
| Checklist do ativo: 4. Segurança e configuração | Anexo I › 4, uma lista por ativo (ou “Não se aplica”, padrão para monitor) |
| Fotos do equipamento / do número de série | Anexo I › 5. Registro visual (marcado sozinho) + **Anexo II** com as fotos |
| Data do preenchimento (automática, fuso de São Paulo) | “Cidade - UF, **09** de **outubro** de **2026**.” |
| **E-mail** | **Não entra no documento.** Fica só no registro `.json` e no envio D4Sign. |

**Vários itens:** “+ Adicionar outro ativo” e “+ Acessórios” criam quantos blocos forem necessários. Para entregar só acessórios, remova o ativo; as seções do Anexo I que dependem de ativo mostram “Não se aplica”. Ao escolher o tipo de ativo, o checklist é sugerido (ex.: monitor sem bateria, câmera, sistema nem segurança), e uma avaria ou falha exige observação. As fotos são reduzidas no navegador (máx. 6 do equipamento e 3 do número de série por ativo).

**Ajustes de layout feitos sobre o modelo:**
- quebra de página antes da Cláusula 2 e do Anexo I, para o layout não depender da quantidade de itens;
- margem inferior de ~3,7 cm, para o texto não passar por cima da arte do rodapé, que é parte da imagem de fundo;
- colunas fixas no checklist;
- numeração 4 e 5 corrigida no Anexo I;
- remoção da página em branco do final.

O modelo `.docx` em si continua intacto.

**Buscar no Microsoft 365:** no topo dos dados do colaborador, digite o início do nome, do sobrenome ou do e-mail e escolha a pessoa (só contas ativas). O formulário recebe nome, e-mail, telefone, CEP, endereço e início na empresa, tudo editável. **CPF e RG não ficam no diretório** e são sempre digitados; ao escolher outra pessoa, esses dois campos são limpos. Os dados vêm do Entra ID pelo Microsoft Graph (`diretorio.py`, rotas `/api/colaboradores`), com o mesmo aplicativo do envio de e-mail e a permissão **User.Read.All**:

| Microsoft 365 (“Gerenciar informações de contato”) | Formulário |
|---|---|
| Nome + Sobrenome | Nome completo (o nome de exibição “Fulano \| Empresa Exemplo” não é usado) |
| E-mail | E-mail do colaborador |
| Celular (ou Telefone comercial) | Telefone |
| Endereço, no padrão **“Rua X, 123, Apto 4”** | Rua, Número e Complemento |
| CEP | CEP; a BrasilAPI completa o Bairro (que não existe no M365) e a UF, se o Estado estiver vazio |
| Cidade / Estado (sigla ou por extenso) | Cidade / UF |
| Data de contratação (Entra ID › Usuário › Propriedades › Informações do trabalho; não aparece no centro de administração do M365) | Início na empresa |

**Busca de CEP:** ao digitar os 8 dígitos, o servidor consulta a BrasilAPI (`/api/cep/v2/{cep}`) e preenche Rua, Bairro, Cidade e UF, levando o cursor ao campo Número. Tudo continua editável. Se o CEP não existir ou o serviço estiver fora do ar, a tela avisa e o endereço é digitado à mão. CEPs gerais de cidade vêm sem rua e bairro. A consulta passa pela rota `/api/cep/<cep>` do próprio app, que respeita o login do site.

### Comparar entrega e devolução

Menu **Comparar termos**: envie o PDF do termo de entrega e o do termo de devolução, ou escolha entre os termos gerados. O sistema lê os dois PDFs (gerados por este app, inclusive a versão assinada na D4Sign) e monta um relatório com o resultado **Liberado** ou **Pendente**.

| Situação | Nível |
|---|---|
| Ativo ou acessório entregue e não devolvido, ou devolvido em quantidade menor | **Pendência** |
| Item do checklist (condições físicas ou funcionalidade) OK na entrega e com Avaria/Falha na devolução | **Pendência** |
| Estado de conservação caiu 2 níveis ou mais (ex.: Excelente → Recondicionado) | **Pendência** |
| Termos de CPFs diferentes | **Pendência** |
| Estado caiu 1 nível (ex.: Excelente → Bom): possível desgaste natural (Cláusula 7) | Atenção |
| Avaria já registrada na entrega, “Não se aplica” em só um dos termos, item extra devolvido, marca/modelo diferente, devolução com data anterior | Atenção |

Níveis de conservação: Novo (Lacrado) = Excelente > Bom > Recondicionado. Ativos são casados pelo número de patrimônio/série, sem diferenciar maiúsculas, espaços e hífens; acessórios, pelo nome e patrimônio. O relatório fica salvo em `saida/comparativos/` e pode ser impresso ou salvo em PDF pelo botão da página. Termos antigos, gerados antes do checklist por ativo, são lidos, mas o checklist aparece como “não encontrado” (Atenção).

#### Liberação manual

Quando o resultado é **Pendente**, o relatório mostra o bloco **Liberação manual**. Depois da análise interna, o responsável marca **Liberar? Sim/Não**, escreve a justificativa e clica em **Registrar decisão**. A decisão fica gravada em nome de **quem está logado**: não há como escolher outro nome, e o login já confirma a pessoa com senha e código por e-mail.

Só quem está em `RESPONSAVEIS` (`liberacao.py`) vê o formulário. Os outros usuários do site veem o relatório, mas não podem liberar. Com **Sim**, o comparativo passa a **Liberado manualmente**. Com **Não**, ele continua Pendente e pode receber outra decisão depois. Todas as decisões ficam no `.json` do comparativo, com nome, e-mail, justificativa e data. Decisões antigas, confirmadas por código, continuam aparecendo no histórico.

#### Envio de e-mail (Microsoft Graph)

Os códigos do login saem de **suporte@empresa.com.br** pelo **Microsoft Graph**. O sistema usa um aplicativo do Entra ID sem usuário logado (fluxo *client credentials*), então nenhuma senha de e-mail fica guardada. Para testar sem e-mail, `EMAIL_SIMULADO=true` mostra o código só no console do servidor. **Nunca** use essa opção no site publicado.

**Configuração no Microsoft 365 (uma vez, por um administrador):**

1. Em https://entra.microsoft.com, abra **Aplicativos → Registros de aplicativo → Novo registro**. Use o nome "Termos Empresa – envio de e-mail" e o tipo de conta "Somente este diretório organizacional". Não precisa de URI de redirecionamento.
2. Em **Permissões de API → Adicionar permissão → Microsoft Graph → Permissões de aplicativo**, marque **Mail.Send** e **User.Read.All** (busca do colaborador no Microsoft 365) e clique em **Conceder consentimento do administrador**. Depois de mudar permissões, reinicie o site: o token do Graph fica guardado por até 1 hora.
3. Em **Certificados e segredos → Novo segredo do cliente**, copie o **Valor**. Coloque a data de vencimento em `GRAPH_SECRET_VENCE` (AAAA-MM-DD): 30 dias antes, o site mostra um aviso para quem estiver logado. Quando o segredo vence, os códigos de login deixam de chegar e ninguém entra.
4. Em **Visão geral**, copie o **ID do diretório (locatário)** e o **ID do aplicativo (cliente)**.
5. No `.env`, preencha `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET` e `EMAIL_REMETENTE=suporte@empresa.com.br`.
6. **Recomendado: restrinja o aplicativo à caixa suporte@.** Sozinha, a permissão Mail.Send deixa o aplicativo enviar como **qualquer** caixa da empresa. No PowerShell do Exchange Online (`Connect-ExchangeOnline`):
   ```powershell
   New-DistributionGroup -Name "Termos Empresa - remetentes" -Alias termos-remetentes -Type Security -Members suporte@empresa.com.br
   New-ApplicationAccessPolicy -AppId <ID do aplicativo> -PolicyScopeGroupId termos-remetentes@empresa.com.br -AccessRight RestrictAccess -Description "Termos Empresa: só envia como suporte@"
   Test-ApplicationAccessPolicy -AppId <ID do aplicativo> -Identity suporte@empresa.com.br   # deve dar Granted
   ```
   A política pode levar até 1 hora para valer.

Os e-mails enviados ficam na pasta **Itens Enviados** do suporte@.

### Onde ficam os arquivos gerados

Em `saida/`, um par por termo:

- `Termo_Responsabilidade_<Nome>_<data_hora>.pdf` (entrega) ou `Termo_Devolucao_<Nome>_<data_hora>.pdf` (devolução)
- `Termo_Responsabilidade_<Nome>_<data_hora>.json` com os dados, o e-mail do colaborador e o resultado do envio D4Sign

### D4Sign (V2)

O módulo `d4sign.py` já está pronto e é chamado a cada termo gerado, mas roda em **modo simulação** (`D4SIGN_ENABLED=false`): não envia nada, só registra para quem enviaria (e-mail do colaborador + **um** responsável da Empresa como testemunha).

O responsável da Empresa é escolhido em “Dados do colaborador”: `marcos@empresa.com.br` vem marcado por padrão e pode ser trocado por `paula@empresa.com.br` — nunca os dois no mesmo termo. A lista fica em `D4SIGN_RESPONSAVEIS_EMPRESA` no `.env` (o primeiro é o padrão). Termos antigos, gerados antes dessa escolha, continuam com a Paula ao serem reenviados.

Para ativar:

1. Crie a conta de testes em https://sandbox.d4sign.com.br/criar.html e **peça a ativação da API** a suporte@d4sign.com.br. As chaves ficam no menu "Dev API".
2. Copie `.env.example` para `.env` e preencha `D4SIGN_TOKEN_API` e `D4SIGN_SAFE_UUID` (cofre). `D4SIGN_CRYPT_KEY` só é necessário se estiver habilitado na conta; `D4SIGN_FOLDER_UUID` é opcional.
3. Mude `D4SIGN_ENABLED=true`, reinicie e gere um termo de teste: o colaborador e a Empresa devem receber o e-mail da D4Sign.
4. Para produção, troque para `D4SIGN_BASE_URL=https://secure.d4sign.com.br/api/v1` e use as chaves da conta real.

Fluxo implementado: upload do PDF no cofre → (webhook, se configurado) → cadastro dos 2 signatários (`createlist`) → envio dos e-mails (`sendtosigner`). O papel de cada um é configurado em `D4SIGN_ACT_COLABORADOR` e `D4SIGN_ACT_EMPRESA` (`1` = Assinar). Confirme com o suporte se a Empresa deve entrar como "Assinar como parte" (`4`).

**Limite de requisições:** o plano padrão permite **10 requisições por hora**. Cada termo usa 3, ou seja, cerca de 3 termos por hora. Para aumentar, fale com comercial@d4sign.com.br.

**Falhas e reenvio:** se o envio falhar (limite atingido, chave errada…), o PDF continua salvo, a mensagem da D4Sign fica no `.json` e a tela "Termos gerados" mostra **Falhou** com o botão **Reenviar**. O reenvio continua da etapa que parou, sem duplicar o documento no cofre.

**Status das assinaturas (Webhook 2.0 com HMAC):**

1. Na D4Sign (Dev API), ative o Webhook 2.0 e gere a "Secret Key MAC". Coloque a chave em `D4SIGN_HMAC_SECRET`.
2. Com o site publicado em HTTPS, preencha `SITE_URL_PUBLICA` e `D4SIGN_WEBHOOK_SEGREDO`.
3. Rode **uma vez** `python app.py registrar-webhook`. Isso cadastra o webhook para o cofre inteiro, sem gastar requisição a mais por termo. Rode de novo se o endereço do site ou o segredo mudarem.

A D4Sign passa a avisar o sistema em `/webhook/d4sign/<segredo>`, e a coluna "Assinatura" mostra **Aguardando (1/2)**, **Assinado**, **Cancelado** ou **E-mail não entregue**. Essa rota não pede o login do site. Ela é protegida pelo segredo na URL e pelo cabeçalho `Content-Hmac` (`sha256=` + HMAC-SHA256 do UUID do documento). Avisos sem HMAC válido são recusados. Avisos sem `event_datetime` legível, ou fora do prazo (`D4SIGN_WEBHOOK_TOLERANCIA_HORAS`, padrão 24 h), também são recusados (400). O aviso de **documento finalizado** só é gravado depois que o sistema confirma na API da D4Sign (`GET /documents/{uuid}`, situação 4 = Finalizado; por isso o `D4SIGN_TOKEN_API` precisa estar preenchido). Se a consulta falhar (503) ou a situação não for "finalizado" (409), o termo não muda e a recusa vai para a Auditoria como `webhook_recusado`.

### Assistente de IA

Em todas as telas (para quem está logado), o balão **Dúvidas?** no canto inferior direito abre um chat com IA. As perguntas sugeridas e o que a IA sabe mudam conforme a tela (`TELAS` em `assistente.py`):

| Tela | Perguntas sugeridas (exemplos) | O que a IA vê |
|---|---|---|
| Novo termo | estado de conservação, como descrever avaria, revisar checklist | os ativos e acessórios já preenchidos |
| Termos gerados | status de assinatura, envio que falhou, "Não enviado (V2)" | quantos termos há por tipo e por status |
| Comparar termos | como funciona, quais PDFs, o que deixa Pendente | quantos comparativos há por situação |
| Comparativo aberto | explicar pendências, liberar com pendência, justificativa | pontos encontrados e situação de cada item |

A IA roda na **Groq** (`POST https://api.groq.com/openai/v1/chat/completions`). Para ativar, preencha no `.env` e reinicie:

- `GROQ_API_KEY=` chave criada em https://console.groq.com/keys
- `IA_MODELO=` (opcional) padrão `openai/gpt-oss-120b` (raciocínio "low", só a resposta final vai para a tela)
- `IA_MODELO_RESERVA=` (opcional) padrão `qwen/qwen3.8-27b`: usado quando o principal atinge o limite ou sai do ar

Os modelos disponíveis para a chave aparecem em `GET https://api.groq.com/openai/v1/models`.

**Limites da Groq** (por modelo, no plano da conta atual): cerca de 1.000 perguntas por dia e 8.000 tokens por minuto, ou seja, umas 5 perguntas por minuto em cada modelo. Por isso:

- limite atingido (429) no principal → vai direto para o reserva, que tem cota própria;
- os dois no limite por minuto → espera o tempo que a Groq informa (`retry-after`, até 20 s) e tenta de novo;
- falha passageira (500/502/503/498, rede) → repete uma vez e depois usa o reserva;
- tudo isso em até 90 s; se ainda assim falhar, a mensagem aparece no chat com o botão **Tentar de novo**.

Para ter limites maiores, mude o plano da conta em https://console.groq.com/settings/billing (sem alterar o código).

Sem `GROQ_API_KEY`, o balão não aparece. A chave fica só no servidor (o navegador fala com `/api/assistente`, que exige login). **LGPD:** vão para a IA apenas os ativos e acessórios (tipo, modelo, estado, checklist e observações), os pontos do comparativo e contagens, nunca nome, CPF, RG, endereço, e-mail, número de patrimônio ou fotos. Cada usuário pode fazer até 30 perguntas a cada 10 minutos. A conversa não é gravada no servidor.

### Segurança: chaves, publicação, backup e testes

**Chaves.** No Windows (uso local), ficam no `.env`, criptografadas com DPAPI (`python segredos.py proteger`). No
servidor Linux, cada chave é um arquivo em `secrets/` (pasta 700, arquivos 600, dono = usuário do app), lido pelo
padrão `NOME_FILE`; o `.env` só tem configuração não sensível. `dpapi:` não abre no Linux: o sistema recusa subir e
diz qual chave falta. Para mover as chaves de um `.env` antigo: `sudo python3 migrar_segredos.py --dry-run`.
Nenhum valor de chave aparece em log, tela, auditoria ou console (`segredos.py`).

**Publicação.** Código e dados vão por caminhos separados:

| Script | Leva | Nunca leva |
|---|---|---|
| `publicar.ps1` (atualizar o servidor) / `empacotar.ps1` (zip para outro PC) | só código | `.env`, `secrets/`, `saida/`, `.venv`, `chave_sessao`, `usuarios.json`, backups |
| `migrar_dados.ps1` (uma vez) | `saida/` (com aviso de CPF/RG, `-DryRun` e confirmação) | `chave_sessao`; `.env` só com `-ComEnv`, e só se não tiver chave em claro |

As regras ficam em `pacote.ps1`; o pacote gerado é conferido e apagado se tiver item proibido.

**Backup e restauração.** `sudo termo-ativos-backup` (o `backup.sh` instalado em `/usr/local/sbin`, dono root, para que o seu usuário não altere o que roda como root) cifra com age para uma chave pública (o servidor não consegue abrir
os backups), em arquivos separados para dados e chaves, com `.sha256`. `./restaurar.sh arquivo.age chave.txt
pasta-vazia` confere o checksum e abre numa pasta nova (nunca sobrescreve). Passo a passo e teste mensal:
SERVIDOR.md, etapa 9 e "Restaurar um backup".

**Testes** (na pasta do projeto, um script por área; cada um sai com erro na primeira falha):

```powershell
Get-ChildItem testes\teste_*.py | % { .venv\Scripts\python.exe $_.FullName }
```

`teste_regressao.py` garante que não há chave em claro no repositório, que a aplicação não sobe em produção sem
`SECRET_KEY`, que toda rota fora da lista pública exige login e que os pacotes não levam itens proibidos;
`teste_rede.py` (limite por IP, origem dos POSTs, IP confiável, webhook com a D4Sign simulada, CSP), `teste_permissoes.py` (LGPD) e
`teste_segredos.py` (chaves e subida em produção) cobrem o restante do endurecimento.

**Antes de cada commit** (uma vez por clone: `git config core.hooksPath .githooks`), o `.githooks/pre-commit`
barra chave em claro e arquivo proibido com `procurar_segredos.py --staged` e com o
[gitleaks](https://github.com/gitleaks/gitleaks) (binário ou imagem Docker fixada; regras em `.gitleaks.toml`).
**Antes de publicar:** `./verificar_dependencias.sh` (pip-audit e hashes).

### Estrutura

```
app.py              rotas web, validação e login
acesso.py           login: usuários, permissões, senhas, bloqueio e código por e-mail
configuracao.py     modo produção, conferência da configuração na subida e opções do proxy confiável
segredos.py         leitura das chaves (.env, dpapi:, NOME_FILE) e mascaramento em logs e telas
limites.py          limite de requisições por IP (login, senha, assistente)
auditoria.py        registro encadeado e selado de tudo o que acontece
assistente.py       assistente de IA do formulário (Groq)
gerador.py          preenchimento do .docx e conversão para PDF
d4sign.py           integração D4Sign (simulação enquanto D4SIGN_ENABLED=false)
cep.py              consulta de endereço pelo CEP (BrasilAPI)
diretorio.py        dados do colaborador no Microsoft 365 (Microsoft Graph, menos CPF e RG)
comparativo.py      leitura dos PDFs e comparativo entrega x devolução
liberacao.py        quem libera comparativos pendentes e envio de e-mail (Microsoft Graph)
templates/          páginas do site (base, novo termo, termos gerados)
static/             CSS, JavaScript, imagens e as fontes Inter (servidas pelo próprio site)
modelo/             modelo oficial do termo (não é alterado)
saida/              PDFs e registros gerados (fora do git, da imagem e dos pacotes)
secrets/            chaves no servidor Linux (fora do git, da imagem e dos pacotes)
testes/             testes automatizados (teste_*.py) e apoio.py

Servidor: docker-compose.yml, Dockerfile, Caddyfile, atualizar.sh, backup.sh, restaurar.sh,
          migrar_segredos.py, verificar_dependencias.sh
Windows:  publicar.ps1, empacotar.ps1, pacote.ps1, migrar_dados.ps1, iniciar_windows.bat
Git:      .githooks/pre-commit, .gitleaks.toml, procurar_segredos.py
```

### Observações sobre o modelo

- Para trocar o modelo, substitua `modelo/termo_responsabilidade.docx` mantendo os mesmos rótulos (“Nome:”, “Equipamento:”, “Cidade - UF, …”).
