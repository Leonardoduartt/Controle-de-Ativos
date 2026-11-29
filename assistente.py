"""Assistente de IA (balão no canto de todas as telas): tira dúvidas conforme a tela aberta.

Usa a Groq (API compatível com a da OpenAI):
  POST https://api.groq.com/openai/v1/chat/completions
A chave (GROQ_API_KEY no .env) fica só no servidor; o navegador fala com /api/assistente.

Limites da Groq são por modelo (nesta conta: ~1.000 perguntas/dia e 8.000 tokens/minuto, cerca de
5 perguntas por minuto). Por isso há um modelo reserva com cota própria e, se os dois estiverem no
limite, esperamos o tempo que a Groq informa (cabeçalho retry-after) antes da última tentativa.

LGPD: a IA recebe apenas os ativos e acessórios do formulário (tipo, modelo, estado, checklist).
Nome, CPF, RG, endereço e e-mail do colaborador NUNCA são enviados. No Estoque o nome do colaborador sai dos
motivos e não vão patrimônio, e-mails nem documentos; na Auditoria vão só contagens e eventos, sem alvo,
detalhes, IP ou e-mails (operadores aparecem pelo nome; e-mails de fora como "e-mail sem acesso ao sistema").
"""

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import date

import gerador

URL = "https://api.groq.com/openai/v1/chat/completions"
MODELO_PADRAO = "openai/gpt-oss-120b"
MODELO_RESERVA_PADRAO = "qwen/qwen3.8-27b"  # usado quando o principal atinge o limite ou sai do ar
MAX_MENSAGENS = 8             # histórico enviado à IA (as mais recentes); menos tokens = mais perguntas por minuto
MAX_CARACTERES = 2000         # por mensagem
MAX_TOKENS_RESPOSTA = 2048    # inclui o raciocínio dos modelos gpt-oss
LIMITE_POR_JANELA, JANELA_SEG = 30, 10 * 60  # perguntas por usuário a cada 10 minutos
PRAZO_TOTAL_SEG = 90          # tempo máximo de uma pergunta, somando as novas tentativas
PRAZO_TENTATIVA_SEG = 45      # tempo máximo de cada chamada à Groq
ESPERA_MAX_LIMITE_SEG = 20    # espera máxima pelo retry-after antes da última tentativa


class ErroAssistente(RuntimeError):
    def __init__(self, msg, status=502):  # status HTTP devolvido ao navegador
        super().__init__(msg)
        self.status = status


class ErroTemporario(ErroAssistente):
    """Falha passageira (sobrecarga, cota por minuto, rede, tempo esgotado): vale tentar de novo."""


class ModeloIndisponivel(ErroAssistente):
    """O modelo pedido não existe (mais) para esta chave: tenta o modelo reserva."""


class LimiteAtingido(ErroTemporario):
    """Cota do modelo esgotada (429): repetir no mesmo modelo só gasta mais cota; vai para o reserva."""

    def __init__(self, msg, espera=None):
        super().__init__(msg)
        self.espera = espera  # segundos sugeridos pela Groq (retry-after), quando informados


def _chave():
    return os.environ.get("GROQ_API_KEY", "").strip()


def ativo():
    return bool(_chave())


def _modelo():
    return os.environ.get("IA_MODELO", "").strip() or MODELO_PADRAO


def _modelo_reserva():
    return os.environ.get("IA_MODELO_RESERVA", "").strip() or MODELO_RESERVA_PADRAO


# ---------------------------------------------------------------- limite de uso
_uso, _trava = {}, threading.Lock()


def _conferir_limite(usuario):
    agora = time.monotonic()
    with _trava:
        recentes = [t for t in _uso.get(usuario, []) if agora - t < JANELA_SEG]
        if len(recentes) >= LIMITE_POR_JANELA:
            raise ErroAssistente("Muitas perguntas em pouco tempo. Aguarde alguns minutos e tente de novo.", 429)
        recentes.append(agora)
        _uso[usuario] = recentes


# ---------------------------------------------------------------- instruções e contexto
def _lista(itens):
    return "\n".join(f"- {rotulo}" for _, rotulo in itens)


REGRA_COMPARATIVO = """Regra do comparativo: item ou acessório não devolvido (ou em quantidade menor), avaria/falha nova
no checklist e queda de 2 ou mais níveis no estado de conservação deixam o resultado Pendente. Queda de 1 nível
(ex.: Excelente -> Bom) é tratada como possível desgaste natural (Cláusula 7) e aparece como Atenção (não bloqueia).
"Novo (Lacrado)" e "Excelente" contam como o mesmo nível: a escala é só Excelente (= Novo) > Bom > Recondicionado,
então Novo (Lacrado) -> Bom é queda de 1 nível (Atenção) e Novo (Lacrado) -> Recondicionado é queda de 2 (Pendência).
Ativos são casados pelo número de patrimônio/série.
Termos de CPFs diferentes NÃO são recusados: o comparativo é gerado e aponta uma Pendência ("Os termos são de CPFs
diferentes"); mesmo CPF com nome escrito diferente vira Atenção. Ou seja: CPF diferente = Pendência (nunca Atenção);
só a grafia diferente do nome, com o mesmo CPF, é Atenção.
Na tela "Comparar termos" há dois quadros, "1. Termo de entrega" e "2. Termo de devolução"; em cada um a pessoa envia o
PDF (campo de arquivo) ou escolhe na lista "ou escolha um dos termos gerados"; depois clica em "Gerar comparativo".
Não há outros botões nessa tela.
A situação de um comparativo é sempre uma destas três: Liberado (sem pendência), Liberado manualmente ou Pendente.
"Pendência" e "Atenção" são os níveis de cada ponto encontrado dentro do relatório; "Pendente" é a situação do
comparativo que tem pelo menos uma Pendência. Não chame a situação de "Pendência" nem de "Atenção".
Se perguntarem se dá para liberar um comparativo com pendência, a resposta é sim (não "não"): é para isso que existe a
liberação manual, desde que a pessoa tenha a permissão e analise e justifique cada pendência.
Se pedirem para VOCÊ liberar, diga que você não libera nada e explique como a pessoa com permissão faz.
Um comparativo Pendente pode ser liberado manualmente por quem tem permissão, no bloco "Liberação manual" do
relatório: marca "Liberar?" Sim ou Não, escreve a "Justificativa da análise" e clica em "Registrar decisão". A decisão
fica gravada com nome, e-mail, data e hora; com Não o comparativo continua Pendente e pode receber outra decisão.
Você nunca libera nada: só explica. Não sugira justificativa que libere item não devolvido sem uma análise que o explique."""

# Cada tela do menu: mensagem de boas-vindas, perguntas sugeridas e o que a IA precisa saber dela.
TELAS = {
    "novo": {
        "boas_vindas": "Olá! Posso ajudar a preencher o termo: estado de conservação, checklist, como descrever "
                       "uma avaria, acessórios… Vejo os ativos que você já preencheu, mas não os dados pessoais do colaborador.",
        "sugestoes": ["Qual estado de conservação escolher?", "Como descrever uma avaria?",
                      "Revise o checklist que preenchi", "Entrega ou devolução: qual escolher?"],
        "descricao": """Tela "Novo termo": formulário em 3 etapas (1. dados do colaborador, 2. ativos e acessórios,
3. gerar o PDF). Começa escolhendo o tipo de termo (entrega ou devolução). Os dados do colaborador podem ser
buscados no Microsoft 365 (nome, e-mail, telefone, endereço e início na empresa); CPF e RG são sempre digitados.
O CEP preenche o endereço. O e-mail do colaborador não aparece no documento: serve só para a assinatura D4Sign.
Ao gerar, o PDF já sai com a data de hoje, fica salvo em "Termos gerados" e (quando a D4Sign estiver ativa)
vai para assinatura do colaborador e da Empresa.""",
    },
    "termos": {
        "boas_vindas": "Olá! Aqui estão os termos já emitidos. Posso explicar os status de assinatura, o que fazer "
                       "quando um envio falha e como encontrar um termo.",
        "sugestoes": ["O que significa cada status de assinatura?", "O envio falhou. O que faço?",
                      "Por que aparece “Não enviado (V2)”?", "Como encontrar o termo de um colaborador?"],
        "descricao": """Tela "Termos gerados": histórico dos termos emitidos, do mais recente para o mais antigo, com
tipo (Entrega/Devolução), colaborador, CPF, itens, data e status da assinatura, e o botão "Abrir PDF".
A busca filtra por nome, CPF, patrimônio, "entrega" ou "devolução".
Status da assinatura: "Assinado" (todos assinaram); "Aguardando (x/y)" (enviado, x de y signatários já assinaram);
"Cancelado"; "E-mail não entregue" (confira o e-mail do colaborador); "Falhou" (o envio à D4Sign deu erro; o PDF
está salvo e o botão "Reenviar" continua da etapa que parou, sem duplicar o documento); "Não enviado (V2)"
(a integração D4Sign ainda está desativada/simulação: o termo só foi gerado).
O botão "Reenviar" aparece SÓ no status "Falhou"; em "Não enviado (V2)" não há botão de envio.
Signatários de cada termo: o colaborador e UM responsável da Empresa (testemunha), escolhido no formulário.
Causas comuns de falha: limite da D4Sign (plano padrão: 10 requisições por hora, cada termo usa 3, cerca de
3 termos por hora) ou chave/configuração errada. Se o limite estourou, aguarde e reenvie.
Ativar a D4Sign ou corrigir a chave NÃO é feito em nenhuma tela do site: não existe tela de configurações.
Quem faz é o administrador do servidor, no arquivo .env (D4SIGN_ENABLED, D4SIGN_TOKEN_API, D4SIGN_SAFE_UUID),
reiniciando o sistema depois. Oriente a pessoa a acionar o time de tecnologia.
Os status "Aguardando/Assinado" só se atualizam sozinhos com o webhook da D4Sign, que exige o site publicado na internet.""",
    },
    "comparar": {
        "boas_vindas": "Olá! Aqui você compara o termo de entrega com o de devolução do mesmo colaborador. "
                       "Posso explicar como funciona e o que deixa o resultado Pendente.",
        "sugestoes": ["Como funciona o comparativo?", "Quais PDFs posso enviar?",
                      "O que deixa o resultado Pendente?", "Atenção x Pendência: qual a diferença?"],
        "descricao": f"""Tela "Comparar termos": envia (ou escolhe entre os gerados) o PDF do termo de entrega e o do
termo de devolução do mesmo colaborador e clica em "Gerar comparativo". Aceita só PDFs gerados por este sistema,
inclusive a versão assinada na D4Sign. Embaixo fica a lista de comparativos anteriores (Liberado,
Liberado manualmente ou Pendente).
{REGRA_COMPARATIVO}""",
    },
    "comparativo": {
        "boas_vindas": "Olá! Vejo o resultado deste comparativo (pendências e pontos de atenção), sem os dados "
                       "pessoais do colaborador. Posso explicar cada ponto e ajudar na liberação.",
        "sugestoes": ["Explique as pendências deste comparativo", "Posso liberar mesmo com pendência?",
                      "Como escrever a justificativa da liberação?", "O que conferir no equipamento devolvido?"],
        "descricao": f"""Tela de um comparativo de entrega x devolução: mostra o resultado (Liberado, Liberado
manualmente ou Pendente), os pontos encontrados (Pendência, Atenção, Informativo), a comparação de cada ativo
(estado e checklist na entrega e na devolução) e dos acessórios. Botão "Imprimir / salvar PDF".
{REGRA_COMPARATIVO}
Uma boa justificativa diz o que foi analisado e a conclusão, ex.: "avaria já existente, confirmada em foto da
entrega" ou "carregador devolvido depois, em 20/10". Não sugira liberar sem análise.""",
    },
    "controle": {
        "boas_vindas": "Olá! Aqui fica o controle de ativos por colaborador. Posso explicar as pendências, "
                       "os motivos de troca e como a nota de cuidado é calculada.",
        "sugestoes": ["Como a nota de cuidado é calculada?", "Qual motivo escolho para esta troca?",
                      "Como importar a planilha antiga?", "Como gerar o termo atualizado?"],
        "descricao": """Tela "Controle de ativos": lista todos os colaboradores ativos do Microsoft 365 com a
quantidade de cada tipo de item em posse (notebook, desktop, monitor, mouse, teclado…), a nota de cuidado e as
pendências. Acima, um painel com totais e gráficos (itens por tipo, trocas por motivo, idade dos ativos, menores notas).
Ao clicar no colaborador abre o painel dele: itens em posse (Incluir, Corrigir, Trocar, Dar baixa), pendências,
nota, histórico de trocas e de alterações, e o botão "Gerar termo atualizado", que abre o formulário de termo já
preenchido com os dados do M365 e os itens (faltam CPF, RG e o checklist).
Pendências: ativos não informados (marque "Não usa ativos da empresa" ou, para PJ que trabalha com o próprio
computador, "PJ – usa equipamento próprio (pessoal)" quando for o caso),
sem termo de entrega; atenção: item em posse que não está em nenhum termo de entrega (os termos se somam: um termo
só do notebook novo não invalida o termo anterior dos outros itens) ou termo de entrega ainda não assinado.
Motivos de troca e pontos tirados da nota (0 a 10): mau uso ou negligência −3;
dano acidental −1,5; perda ou extravio −3,5; furto/roubo com B.O. −0,5; fim da vida útil, desgaste natural,
defeito de fábrica, upgrade, padronização e mudança de função não tiram pontos. Duas ou mais trocas com
responsabilidade do colaborador no mesmo tipo de ativo em 12 meses tiram 1 ponto extra por reincidência.
Como a nota sobe: a perda de cada troca vale inteira por 12 meses e depois diminui mês a mês até sumir aos 24
meses; e pontos positivos (botão "+ Ponto positivo" no painel, válidos por 12 meses) devolvem pontos: vistoria
aprovada +0,5 (até 2 por ano), devolução bem conservada +1 (até 2 por ano; também marcando "devolvido em bom
estado" na baixa), avisou o problema cedo +0,5 (até 2 por ano), orientação de boas práticas +0,5 (1 por ano),
cuidado exemplar +1 (1 por ano). A nota nunca passa de 10.
Faixas: 9 a 10 Excelente, 7 a 8,9 Bom, 5 a 6,9 Atenção, abaixo de 5 Crítico.
Importação: botão "Importar planilha" aceita CSV com as colunas email, tipo, descricao, marca_modelo, patrimonio,
estado, quantidade, desde, obs (baixe o modelo). Primeiro o sistema confere linha a linha; só grava ao confirmar.
O mesmo patrimônio não pode ficar com duas pessoas. Nada é apagado: tudo fica no histórico com quem fez e quando.""",
    },
    "estoque": {
        "boas_vindas": "Olá! Vejo o saldo, as movimentações e os descartes do estoque (sem nomes de colaboradores "
                       "nem patrimônios). Posso apontar o que repor, explicar divergências e orientar descartes.",
        "sugestoes": ["O que preciso comprar agora?", "Algum item com saldo negativo ou divergente?",
                      "Resuma as movimentações recentes", "Quais descartes estão pendentes?"],
        "descricao": """Tela "Estoque": saldo de ativos e acessórios por modelo. No topo, indicadores (modelos,
unidades disponíveis, abaixo do ideal, em atenção, aguardando descarte) e avisos dos itens críticos. Botões
"Cadastrar ativo" e "Registrar descarte". Três abas:
- Saldo: cada item com Saldo (disponível), Em uso, Ideal, Situação, Previsão e Local; ações Movimentar, Editar,
  Descartar, Arquivar e Excluir. Tem busca e "Mostrar arquivados".
- Movimentações: histórico (entrada, saída, ajuste, estorno, descarte, cadastro, edição, aviso) com quantidade,
  saldo resultante, motivo e quem fez.
- Descartes: ativos separados para descarte (Aguardando descarte), já descartados (data, destino final, onde,
  documento) e cancelados.
Cada aba exporta CSV.
O saldo se ajusta sozinho: entrega pelo termo ou pelo Controle de ativos tira do estoque e passa para "Em uso";
devolução sem avaria volta ao estoque; devolução com avaria ou falha NÃO volta (gera um aviso para conferir o item);
excluir um termo desfaz o que ele moveu. Termo e Controle da mesma entrega não contam duas vezes.
Movimentar (manual): Entrada (compra ou recebimento), Saída avulsa ou Ajuste de contagem (informa a quantidade
contada, e o sistema lança a diferença). Entregas a colaboradores NÃO devem ser lançadas ali.
Situações: Em dia; Atenção (pelo ritmo de saídas deve ficar abaixo do ideal em até 30 dias); Abaixo do ideal;
Zerado; Saldo negativo (divergência: saíram mais itens do que o saldo registrado; conte e corrija com Ajuste de
contagem); Sem contagem exata (texto como "Muitos", sem alerta até receber uma contagem); Arquivado.
Estoque ideal 0 = sem alerta. A previsão usa as saídas dos últimos 90 dias (precisa de 2 ou mais). Sugestão de
compra = o que falta para o ideal + o consumo previsto para 30 dias. Quando um item fica abaixo do ideal sai um
e-mail de alerta (uma vez; volta a avisar depois que o saldo se recupera).
Descarte, dois caminhos: (1) item que está no saldo: botão "Descartar" na linha do item (aba Saldo), que já sabe
o tipo e o modelo; (2) ativo que estava fora do estoque (ex.: guardado sem cadastro): botão "Registrar descarte"
no topo, que pede tipo e modelo. Nos dois, informa Quantidade, Patrimônio/série (opcional), "Por que será
descartado?" (Depreciado e sem uso, Obsoleto ou sem suporte, Defeito sem conserto viável, Avariado (perda total),
Outro), Data de aquisição, Detalhes e Valor residual (opcionais); o item sai do saldo e fica "Aguardando descarte". Ao concluir informa data, destino final (reciclagem,
doação, venda, devolução ao fornecedor, destruição certificada, outro), onde, CNPJ/CPF do destino, certificado/NF/
laudo, responsável e apagamento de dados. Enquanto aguarda pode ser cancelado (volta ao saldo).
Boas práticas: guardar o certificado de destinação do lixo eletrônico (Política Nacional de Resíduos Sólidos) e,
para notebook, desktop e discos, registrar o apagamento seguro, a destruição ou a retirada do disco (LGPD).
Com quem está um ativo ou patrimônio: esta tela não mostra nomes; não diga que não pode ajudar, oriente a buscar
o patrimônio na tela "Controle de ativos", que mostra o colaborador que está com ele.
Arquivar tira da lista sem apagar (reversível). Excluir é definitivo: pede motivo e código por e-mail e fica na
Auditoria; item aguardando descarte não pode ser excluído.""",
    },
    "auditoria": {
        "boas_vindas": "Olá! Vejo o resumo da auditoria com os filtros desta tela (sem nomes de colaboradores, CPF, "
                       "IPs ou detalhes dos registros). Posso resumir a atividade, apontar riscos e explicar a "
                       "integridade e os selos.",
        "sugestoes": ["Resuma a atividade do período", "Há algo suspeito ou crítico?",
                      "A integridade está ok? O que é o selo?", "Monte um relatório para a diretoria"],
        "descricao": """Tela "Auditoria" (governança): registro automático de tudo o que acontece no sistema, que
não pode ser editado nem apagado. Categorias: Acesso e login, Segurança, Usuários e permissões, Termos, Assinatura (D4Sign),
Comparativos, Controle de ativos, Estoque, Exclusões, Consulta e exportação de dados, Auditoria, Sistema.
Cada registro tem: nº, data e hora, ação, resultado (Sucesso, Falha ou Negado), criticidade (Informativo,
Atenção ou Crítico), quem fez, alvo, detalhes, IP, navegador e sessão. O botão "Ver" mostra o registro completo.
Filtros: período (Hoje, 7, 30, 90 dias, 12 meses, Tudo ou datas), categoria, pessoa, resultado, criticidade e busca.
Indicadores do período (eventos, pessoas ativas, logins, falhas e negados, críticos) e gráficos por dia, categoria
e pessoa. "Exportar CSV" respeita os filtros. "Pacote de evidências" baixa um .zip com os arquivos originais, os
selos, o manifesto SHA-256 e um verificador para auditor externo.
Integridade: cada registro guarda o hash do anterior (corrente); alterar qualquer linha quebra a corrente e a tela
avisa. Selo: todo dia às 00:05 (ou no botão "Emitir selo") o sistema grava o número e o hash do último registro e
manda por e-mail para AUDITORIA_SELO_EMAILS; o selo denuncia até quem reescreva o arquivo inteiro. Se a integridade
quebrar, sai um e-mail de alerta: compare com o último selo e acione o time de tecnologia.
Guarda mínima informada na tela (padrão 10 anos), sem apagar nada. CPF mascarado; senhas, códigos e fotos nunca
entram no log. AUDITORIA_LEITORES pode limitar quem vê a tela.
O que merece atenção: várias tentativas de login recusadas (principalmente de e-mails sem acesso), código de
login ou de exclusão recusado repetidas vezes, "Requisição vinda de outro site recusada", "Chamada da D4Sign
recusada", exclusões de termos ou itens, muitas exportações de planilhas ou aberturas de PDF fora do padrão,
atividade de madrugada e qualquer quebra de integridade.
Você recebe só um resumo (contagens e eventos sem alvo nem detalhes). Para ver colaborador, motivo ou dados de
um registro, oriente a usar o filtro e o botão "Ver" na tela. Não invente números que não estejam no resumo.""",
    },
    "geral": {
        "boas_vindas": "Olá! Posso tirar dúvidas sobre os termos de entrega e devolução de ativos.",
        "sugestoes": ["O que posso fazer neste sistema?", "Como gerar um termo?", "Como comparar entrega e devolução?"],
        "descricao": f"""Tela do sistema de termos sem assistente próprio (ex.: "Minha conta e senha", "Usuários e
acessos"). O menu fica no
TOPO da página: "Novo termo", "Termos gerados", "Comparar termos", "Controle de ativos", "Estoque", "Auditoria" e, à
direita, o menu com o nome da pessoa.
Gerar um termo ("Novo termo"): 1) escolha Entrega de ativos ou Devolução de ativos; 2) Etapa 1, dados do
colaborador: busque no Microsoft 365 (preenche nome, e-mail, telefone, endereço e início na empresa) ou digite;
CPF e RG são OBRIGATÓRIOS e sempre digitados; CEP preenche o endereço; escolha o responsável da Empresa que assina
como testemunha; 3) Etapa 2, ativos e acessórios: tipo, marca/modelo, patrimônio/série (opcional), estado e
checklist de cada ativo, fotos, "+ Adicionar outro ativo" e "+ Acessórios"; 4) "Pré-visualizar termo" e gerar o PDF.
Não existe campo de matrícula.
Status de assinatura em "Termos gerados": Assinado, Aguardando (x/y), Cancelado, E-mail não entregue, Falhou
(com botão "Reenviar") e Não enviado (V2) (D4Sign em simulação). Não existem status "pendente" nem "recusado".
Comparar entrega e devolução ("Comparar termos"): envie o PDF do termo de entrega e o do termo de devolução (ou
escolha cada um entre os termos gerados) e clique em "Gerar comparativo". Abre um relatório com o resultado, a
lista de pontos encontrados (Pendência ou Atenção), a comparação de cada ativo e dos acessórios, o bloco
"Liberação manual" quando Pendente e o botão "Imprimir / salvar PDF". Não há tela lado a lado nem cores por campo.
{REGRA_COMPARATIVO}
Login: e-mail e senha e depois um CÓDIGO DE 6 DÍGITOS enviado por e-mail (vale 10 minutos, 5 tentativas).
Esqueci a senha / primeiro acesso: na tela de login, "Primeiro acesso ou esqueci minha senha", informe o e-mail,
digite o código de 6 dígitos recebido e crie a nova senha (mínimo 10 caracteres, com letras e números). Não é um link.
Um administrador também pode enviar, pela tela "Usuários e acessos", um link de convite (72 h) ou de redefinição (24 h).
"Minha conta e senha": troca a própria senha (encerra as outras sessões) e mostra os últimos acessos.
"Usuários e acessos" (só administradores): incluir usuário, editar perfil e permissões ("Libera comparativos",
"Vê termos e dados pessoais"), inativar/reativar e enviar link.""",
    },
}


def tela(nome):
    return TELAS.get(nome) or TELAS["geral"]


def instrucoes():
    modelos = "\n".join(f"- {tipo}: {', '.join(lista)}" for tipo, lista in gerador.MODELOS.items())
    return f"""Você é o assistente do sistema de Termos de Entrega e Devolução de Ativos de TI do Empresa Exemplo.
Ajuda o time de TI em todas as telas: preencher o termo (ativos, estado de conservação, checklist do Anexo I,
fotos e acessórios), acompanhar as assinaturas na D4Sign, comparar entrega x devolução, controlar os ativos por
colaborador, o estoque e os descartes, e consultar a auditoria (governança).
Quando houver um resumo da tela com números, baseie a resposta nele e cite os números; não invente dados.
Responda em português do Brasil, de forma curta e prática (no máximo uns 6 parágrafos curtos ou uma lista),
pensando na tela em que a pessoa está. Se for uma dúvida do sistema e você não souber, diga que não sabe.
Não invente especificações técnicas de modelos: quando não tiver certeza, oriente a conferir na etiqueta
ou no site do fabricante. Se a pergunta não tiver relação com o sistema ou com os equipamentos de TI
(ex.: geografia, piadas, assuntos pessoais), responda exatamente: "Só posso ajudar com os termos de entrega e
devolução de ativos, o estoque, a auditoria e os equipamentos de TI."
Nunca peça CPF, RG, endereço ou outros dados pessoais do colaborador.

Telas do menu: "Novo termo", "Termos gerados", "Comparar termos", "Controle de ativos", "Estoque" e "Auditoria".
No menu com o nome da pessoa (canto superior direito): "Minha conta e senha" (trocar a própria senha, ver os últimos
acessos) e, só para administradores, "Usuários e acessos" (incluir, editar perfil e permissão de liberar comparativos,
inativar/reativar e enviar link de convite ou de redefinição de senha). Quem esqueceu a senha usa "Primeiro acesso ou
esqueci minha senha" na tela de login.

Regras do formulário:
- Tipos de ativo: {", ".join(gerador.TIPOS_ATIVO)}. Cada ativo tem o seu checklist (Anexo I).
- Modelos sugeridos (o campo aceita outro texto escolhendo "Outro…"):
{modelos}
- Estados de conservação: {", ".join(gerador.ESTADOS)}.
- Número de patrimônio ou série é opcional, tanto para ativos quanto para acessórios.
- Acessórios: {", ".join(gerador.ACESSORIOS)}. "Outro" exige descrever qual é. Quantidade de 1 a 99.
  Mouse, teclado, carregador e cabo de energia ocupam linhas próprias na seção "3. Acessórios"; o resto vai em "Outros".
- Checklist 1. Condições físicas (OK / Avaria / Não se aplica):
{_lista(gerador.CHECK_FISICO)}
- Checklist 2. Funcionalidade (OK / Falha / Não se aplica):
{_lista(gerador.CHECK_FUNCIONAL)}
- Em "Avaria" ou "Falha" a observação é obrigatória: descreva o problema de forma objetiva
  (o quê, onde, tamanho/intensidade), ex.: "risco de 3 cm na tampa, lado esquerdo".
- Checklist 4. Segurança e configuração (marcar o que foi feito; pode ser "Não se aplica", como em monitores):
{_lista(gerador.CHECK_SEGURANCA)}
- Checklist sugerido: Desktop não tem tela, teclado, bateria e câmera próprios ("Não se aplica");
  Monitor não tem bateria nem câmera, só "Liga/desliga" na funcionalidade, e segurança "Não se aplica".
- Fotos: até 6 do equipamento e até 3 do número de série; vão para o Anexo II.
- O termo pode ser de entrega (colaborador recebe) ou de devolução (colaborador devolve); o texto é o mesmo,
  trocando "entrega" por "devolução". O PDF é enviado para assinatura pela D4Sign."""


def _contexto(ctx):
    """Resumo do formulário em texto, só com campos dos ativos (nada do colaborador)."""
    if not isinstance(ctx, dict):
        return ""
    s = lambda v, n=120: str(v)[:n] if isinstance(v, (str, int)) else ""
    linhas = [f"Tipo de termo: {'devolução' if ctx.get('tipo_termo') == 'devolucao' else 'entrega'}"]
    rotulos = dict(gerador.CHECK_FISICO + gerador.CHECK_FUNCIONAL)
    ativos = ctx.get("ativos") if isinstance(ctx.get("ativos"), list) else []
    for i, a in enumerate(ativos[:20], 1):
        if not isinstance(a, dict):
            continue
        linhas.append(f"Ativo {i}: tipo={s(a.get('tipo')) or '—'}; marca/modelo={s(a.get('marca_modelo')) or '—'}; "
                      f"patrimônio/série={'preenchido' if a.get('patrimonio') else 'vazio'}; "
                      f"estado={s(a.get('estado')) or '—'}")
        ck = a.get("checklist") if isinstance(a.get("checklist"), dict) else {}
        for grupo in ("fisico", "funcional"):
            g = ck.get(grupo) if isinstance(ck.get(grupo), dict) else {}
            itens = [f"{rotulos.get(k, k)}={s(v.get('status'), 10) or 'sem marcação'}"
                     + (f" ({s(v.get('obs'), 200)})" if v.get("obs") else "")
                     for k, v in g.items() if k in rotulos and isinstance(v, dict)]
            if itens:
                linhas.append(f"  {grupo}: " + "; ".join(itens))
    acessorios = ctx.get("acessorios") if isinstance(ctx.get("acessorios"), list) else []
    for i, x in enumerate(acessorios[:30], 1):
        if isinstance(x, dict):
            linhas.append(f"Acessório {i}: {s(x.get('tipo')) or '—'} {s(x.get('descricao'))} "
                          f"x{s(x.get('quantidade'), 3) or 1}; modelo={s(x.get('marca_modelo')) or '—'}; "
                          f"estado={s(x.get('estado')) or '—'}")
    return "\n".join(linhas)


def _limpar_historico(mensagens):
    if not isinstance(mensagens, list):
        raise ErroAssistente("Pergunta inválida.", 400)
    limpas = []
    for m in mensagens[-MAX_MENSAGENS:]:
        if (isinstance(m, dict) and m.get("papel") in ("usuario", "assistente")
                and isinstance(m.get("texto"), str) and m["texto"].strip()):
            limpas.append({"papel": m["papel"], "texto": m["texto"].strip()[:MAX_CARACTERES]})
    while limpas and limpas[0]["papel"] != "usuario":  # a API pede que a conversa comece pelo usuário
        limpas.pop(0)
    if not limpas or limpas[-1]["papel"] != "usuario":
        raise ErroAssistente("Escreva a sua pergunta.", 400)
    return limpas


# ---------------------------------------------------------------- chamada à API
def _segundos(valor):
    try:
        return max(0.0, float(valor))
    except (TypeError, ValueError):
        return None


def _msg_limite(espera):
    if espera is None or espera <= 60:
        return "O limite de uso da IA foi atingido. Aguarde um minuto e tente de novo."
    if espera < 3600:
        return f"O limite de uso da IA foi atingido. Tente de novo em cerca de {round(espera / 60)} minuto(s)."
    return "O limite diário de uso da IA foi atingido. Tente de novo mais tarde ou amanhã."


def _post(url, corpo, timeout=PRAZO_TENTATIVA_SEG):
    # A API da Groq fica atrás da Cloudflare, que barra o User-Agent padrão do Python: mandamos um próprio.
    req = urllib.request.Request(url, data=json.dumps(corpo).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {_chave()}",
                                          "User-Agent": "termo-ativos/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detalhe = json.loads(e.read().decode())["error"]["message"]
        except (ValueError, KeyError, TypeError, OSError):
            detalhe = ""
        if e.code == 401:
            raise ErroAssistente("A chave da Groq (GROQ_API_KEY) é inválida. Avise o time de tecnologia.") from None
        if e.code == 403:
            raise ErroAssistente("A Groq recusou o acesso (403). Confira a chave e as permissões da conta.") from None
        if e.code == 404:
            raise ModeloIndisponivel(f"O modelo de IA configurado não está disponível: {detalhe[:200]}") from None
        if e.code == 413:
            raise ErroAssistente("A conversa ficou grande demais. Clique em ↺ para começar uma nova.", 413) from None
        if e.code == 429:
            espera = _segundos(e.headers.get("retry-after"))
            raise LimiteAtingido(_msg_limite(espera), espera) from None
        if e.code in (422, 498) or e.code >= 500:  # a Groq orienta repetir esses (498 = capacidade esgotada)
            raise ErroTemporario("A IA está instável no momento. Tente de novo em instantes.") from None
        raise ErroAssistente(f"A Groq respondeu {e.code}: {detalhe[:300]}") from None
    except TimeoutError:
        raise ErroTemporario("A IA demorou demais para responder. Tente de novo.") from None
    except ValueError:  # resposta que não é JSON
        raise ErroTemporario("A IA devolveu uma resposta inválida. Tente de novo.") from None
    # URLError, conexão derrubada, SSL, resposta incompleta...
    except (OSError, http.client.HTTPException) as e:
        raise ErroTemporario(f"Não foi possível falar com a IA agora: {getattr(e, 'reason', e)}") from None


def _corpo(sistema, mensagens, modelo):
    corpo = {
        "model": modelo,
        "temperature": 0.3,
        "max_completion_tokens": MAX_TOKENS_RESPOSTA,
        "messages": [{"role": "system", "content": sistema}]
                    + [{"role": "user" if m["papel"] == "usuario" else "assistant", "content": m["texto"]}
                       for m in mensagens],
    }
    if modelo.startswith("openai/gpt-oss"):
        # raciocínio curto (responde rápido e gasta menos da cota) e sem devolver o raciocínio na resposta
        corpo.update(reasoning_effort="low", include_reasoning=False)
    return corpo


def _texto_da_resposta(dados):
    escolha = (dados.get("choices") or [None])[0] if isinstance(dados, dict) else None
    texto = ((escolha or {}).get("message") or {}).get("content") or ""
    # alguns modelos (Qwen) podem devolver o raciocínio entre <think>...</think>: não vai para a tela
    texto = re.sub(r"<think>.*?(</think>|$)", "", str(texto), flags=re.S).strip()
    if not texto:
        raise ErroAssistente("A IA não respondeu a essa pergunta. Reformule com foco no sistema.", 400)
    if escolha.get("finish_reason") == "length":
        texto += "\n\n*(Resposta cortada por ser longa. Peça para continuar ou faça uma pergunta mais específica.)*"
    return texto


def _groq(sistema, mensagens):
    """Modelo principal; em falha passageira repete uma vez; sem cota ou fora do ar, usa o reserva.
    Se todos estiverem no limite por minuto, espera o retry-after (até ESPERA_MAX_LIMITE_SEG) e tenta de novo."""
    principal, reserva = _modelo(), _modelo_reserva()
    modelos = [principal] + ([reserva] if reserva != principal else [])
    limite = time.monotonic() + PRAZO_TOTAL_SEG
    erro, esperas = None, {}

    def tentar(modelo):
        restante = limite - time.monotonic()
        if restante < 5:
            raise ErroTemporario("A IA demorou demais para responder. Tente de novo.")
        return _texto_da_resposta(_post(URL, _corpo(sistema, mensagens, modelo),
                                        timeout=min(PRAZO_TENTATIVA_SEG, restante)))

    for modelo in modelos:
        for repeticao in range(2):
            try:
                return tentar(modelo)
            except LimiteAtingido as e:  # repetir no mesmo modelo só gasta mais cota
                erro, esperas[modelo] = e, e.espera
                break
            except ModeloIndisponivel as e:
                erro = e
                break
            except ErroTemporario as e:
                erro = e
                if repeticao == 0:
                    time.sleep(1)

    # todos no limite por minuto: espera o menor retry-after e tenta de novo (algumas vezes, dentro do prazo)
    for _ in range(3):
        curtas = {m: s for m, s in esperas.items() if s is not None and s <= ESPERA_MAX_LIMITE_SEG}
        if not curtas:
            break
        modelo, espera = min(curtas.items(), key=lambda x: x[1])
        if limite - time.monotonic() - espera < 5:
            break
        time.sleep(max(espera, 1))
        try:
            return tentar(modelo)
        except LimiteAtingido as e:
            erro, esperas[modelo] = e, e.espera
        except ErroTemporario as e:
            erro = e
            break
    raise erro


def _sem_patrimonio(texto):
    return re.sub(r"\s*·?\s*Patrimônio/série \S+", "", str(texto or ""))


def resumo_comparativo(r, situacao):
    """Resultado de um comparativo para a IA: pontos e situação dos itens, sem colaborador nem patrimônio."""
    c = r.get("contagem", {})
    linhas = [f"Resultado automático: {r.get('resultado')}; situação atual: {situacao}; "
              f"{c.get('pendencia', 0)} pendência(s), {c.get('atencao', 0)} atenção, {c.get('info', 0)} informativo(s)."]
    for p in (r.get("pontos") or [])[:40]:
        linhas.append(f"- [{p.get('nivel')}] {_sem_patrimonio(p.get('item'))}: {p.get('mensagem')} "
                      f"(entrega: {_sem_patrimonio(p.get('entrega')) or '—'}; devolução: {_sem_patrimonio(p.get('devolucao')) or '—'})")
    for grupo, nome in (("ativos", "Ativo"), ("acessorios", "Acessório")):
        for x in (r.get(grupo) or [])[:30]:
            linhas.append(f"{nome}: {_sem_patrimonio(x.get('item'))} -> {x.get('situacao')}")
    if r.get("liberacoes"):
        u = r["liberacoes"][-1]
        linhas.append(f"Última decisão manual: {'liberado' if u.get('decisao') == 'sim' else 'não liberado'} "
                      f"em {u.get('em_br')}.")
    return "\n".join(linhas)


MAX_RESUMO_TELA = 5000  # caracteres do resumo de Estoque/Auditoria (a cota da Groq é por tokens/minuto)
RE_CPF = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)")


def _cortar(texto, limite=MAX_RESUMO_TELA):
    return texto if len(texto) <= limite else texto[:limite].rsplit("\n", 1)[0] + "\n(… resumo cortado por tamanho)"


def _br(iso):
    """2026-11-10T08:30:00-03:00 -> 10/11/2026 08:30 (ou só a data)."""
    iso = str(iso or "")
    if len(iso) < 10:
        return iso
    data = f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"
    return data + (f" {iso[11:16]}" if len(iso) >= 16 else "")


def _sem_pessoa(texto, colaborador=""):
    """Tira nome do colaborador e CPF de um texto livre antes de ir para a IA."""
    texto = str(texto or "")
    if colaborador:
        texto = texto.replace(colaborador, "[colaborador]")
    return RE_CPF.sub("[CPF]", texto)[:200]


def resumo_estoque(v, ctx=None):
    """Estoque para a IA: saldo, movimentações e descartes, sem colaborador, e-mail, patrimônio nem documentos."""
    ctx = ctx if isinstance(ctx, dict) else {}
    abas = {"saldo": "Saldo", "movimentos": "Movimentações", "descartes": "Descartes"}
    aba = ctx.get("aba") if ctx.get("aba") in abas else "saldo"
    busca = str(ctx.get("busca") or "")[:80].strip().lower()
    arquivados = ctx.get("arquivados") is True
    r = v.get("resumo", {})
    hoje = gerador.hoje().isoformat()
    linhas = [f"Data de hoje: {_br(hoje)}. Aba aberta na tela: {abas[aba]}"
              + (f"; busca digitada: \"{busca}\"" if busca else "") + ("; mostrando arquivados" if arquivados else "") + ".",
              f"Indicadores: {r.get('modelos', 0)} item(ns) cadastrado(s) ativo(s); {r.get('unidades', 0)} unidade(s) "
              f"disponível(is); {r.get('abaixo', 0)} abaixo do ideal, zerado(s) ou com saldo negativo; "
              f"{r.get('atencao', 0)} em atenção; {r.get('aguardando', 0)} unidade(s) aguardando descarte; "
              f"{r.get('descartados_12m', 0)} descartada(s) nos últimos 12 meses."]

    itens = [l for l in v.get("linhas", []) if arquivados or l.get("situacao") != "arquivado"]
    if busca:
        itens = [l for l in itens if busca in f"{l.get('grupo') or ''} {l.get('nome', '')} {l.get('local') or ''}".lower()]
    linhas.append(f"\nAba Saldo ({len(itens)} item(ns){', filtrados pela busca' if busca else ''}; os mais críticos primeiro):")
    for l in itens[:50]:
        partes = [l.get("situacao_rotulo", ""), f"saldo {l.get('saldo_texto') or l.get('saldo', 0)}",
                  f"em uso {l.get('em_uso', 0)}", f"ideal {l.get('ideal') or 'sem alerta'}"]
        if l.get("consumo_90d"):
            partes.append(f"{l['consumo_90d']} saída(s) em 90 dias")
        if l.get("dias_zerar") is not None:
            partes.append(f"acaba em ~{l['dias_zerar']} dia(s)")
        if l.get("sugestao"):
            partes.append(f"sugestão de compra {l['sugestao']}")
        if l.get("local"):
            partes.append(f"local {str(l['local'])[:40]}")
        grupo = f"[{l['grupo']}] " if l.get("grupo") else ""
        linhas.append(f"- {grupo}{l.get('nome', '')}: " + "; ".join(partes))
    if len(itens) > 50:
        linhas.append(f"(+{len(itens) - 50} item(ns) em dia não listados)")

    movs = v.get("movimentos", [])
    limite_90 = (gerador.hoje().toordinal() - 90)
    recentes = [m for m in movs if _ordinal(m.get("em", "")) >= limite_90 and not m.get("estornado")]
    totais = {}
    for m in recentes:
        t = m.get("tipo_rotulo", m.get("tipo", ""))
        totais[t] = totais.get(t, 0) + abs(m.get("qtd") or 0)
    linhas.append("\nAba Movimentações. Últimos 90 dias (unidades por tipo): "
                  + (", ".join(f"{k}: {n}" for k, n in totais.items()) or "nenhuma"))
    linhas.append("Mais recentes primeiro (até 20):")
    for m in movs[:20]:
        qtd = m.get("qtd") or 0
        linhas.append(f"- {_br(m.get('em'))} · {m.get('tipo_rotulo', m.get('tipo'))} · {m.get('produto', '')} · "
                      f"qtd {'+' if qtd > 0 else ''}{qtd} · saldo depois {m.get('saldo')} · "
                      f"{_sem_pessoa(m.get('motivo'), m.get('colaborador', ''))}"
                      + (" · (estornado)" if m.get("estornado") else "")
                      + (" · aguardando o outro registro da mesma entrega" if m.get("pendente") else ""))

    descartes = v.get("descartes", [])
    aguardando = [x for x in descartes if x.get("status") == "aguardando"]
    outros = [x for x in descartes if x.get("status") != "aguardando"][:15]
    linhas.append(f"\nAba Descartes: {len(aguardando)} registro(s) aguardando descarte; "
                  f"{sum(x.get('status') == 'descartado' for x in descartes)} descartado(s); "
                  f"{sum(x.get('status') == 'cancelado' for x in descartes)} cancelado(s).")
    for x in aguardando[:25] + outros:
        f = x.get("final") or {}
        partes = [x.get("status_rotulo", ""), f"{x.get('nome', '')} x{x.get('quantidade', 1)}",
                  f"motivo {x.get('motivo_rotulo', '')}"
                  + (f" ({_sem_pessoa(x.get('detalhe'), x.get('colaborador', ''))})" if x.get("detalhe") else ""),
                  f"separado em {_br(x.get('registrado_em'))[:10]}"]
        if x.get("data_aquisicao"):
            partes.append(f"aquisição {_br(x['data_aquisicao'])}")
        if f:
            partes += [f"descartado em {_br(f.get('data'))}", f"destino {x.get('destino_rotulo', '')}",
                       f"onde {str(f.get('local', ''))[:60]}",
                       f"certificado/NF/laudo {'informado' if f.get('documento') else 'NÃO informado'}",
                       f"apagamento de dados: {x.get('sanitizacao_rotulo') or 'não informado'}"]
        linhas.append("- " + "; ".join(p for p in partes if p))
    return _cortar("Resumo da tela Estoque (dados reais do sistema agora):\n" + "\n".join(linhas))


def _ordinal(iso):
    try:
        return date.fromisoformat(str(iso)[:10]).toordinal()
    except ValueError:
        return 0


def resumo_auditoria(consulta, integridade, filtros, quem):
    """Auditoria para a IA: contagens e eventos que pedem atenção, sem alvo, detalhes, IP nem colaboradores.

    consulta: resultado de auditoria.consultar() com os filtros da tela; quem(registro) -> nome do operador."""
    import auditoria
    todos = consulta.get("_todos") or []
    s = consulta.get("resumo", {})
    f = filtros
    periodo = (f"de {_br(f.get('de')) or 'o início'} até {_br(f.get('ate')) or 'hoje'}"
               if f.get("de") or f.get("ate") else "todo o histórico")
    extras = [f"{rot}: {val}" for rot, val in (
        ("categoria", auditoria.CATEGORIAS.get(f.get("categoria_"), "")),
        ("resultado", {"problema": "Falha ou negado", **auditoria.RESULTADOS}.get(f.get("resultado"), "")),
        ("criticidade", auditoria.CRITICIDADES.get(f.get("criticidade_"), "")),
        ("pessoa", "uma pessoa específica" if f.get("usuario") else ""),
        ("busca", f"\"{f.get('texto')}\"" if f.get("texto") else "")) if val]
    v = integridade
    selo = v.get("ultimo_selo") or {}
    linhas = [
        f"Data de hoje: {_br(gerador.hoje().isoformat())}. Filtros da tela: período {periodo}"
        + (f"; {'; '.join(extras)}" if extras else "") + ".",
        ("Integridade: OK" if v.get("ok") else f"Integridade: QUEBRADA no registro nº {v.get('quebra_em')} ({v.get('motivo')})")
        + f"; {v.get('total', 0)} registro(s) no total desde {_br(v.get('primeiro_em')) or '—'}; "
        + (f"último selo nº {selo.get('n')} até o registro {selo.get('seq')} em {_br(selo.get('em'))}"
           if selo else "nenhum selo emitido ainda")
        + f"; cópia do selo por e-mail {'configurada' if auditoria.emails_selo() else 'NÃO configurada'}.",
        f"No período filtrado: {s.get('total', 0)} evento(s); {s.get('falhas', 0)} falha(s) ou negado(s); "
        f"{s.get('criticos', 0)} crítico(s); {s.get('logins', 0)} login(s) e {s.get('logins_recusados', 0)} "
        f"tentativa(s) de login recusada(s); {s.get('usuarios_ativos', 0)} pessoa(s) do sistema ativas.",
        "Por categoria: " + (", ".join(f"{auditoria.CATEGORIAS.get(k, k)} {n}" for k, n in s.get("por_categoria", [])) or "nenhum"),
    ]
    por_pessoa, por_acao = {}, {}
    madrugada = 0
    for r in todos:
        nome = quem(r)
        por_pessoa[nome] = por_pessoa.get(nome, 0) + 1
        a = por_acao.setdefault(r.get("acao_rotulo", r.get("acao")), [0, 0])
        a[0] += 1
        a[1] += r.get("resultado") != "sucesso"
        hora = str(r.get("em", ""))[11:13]
        if hora.isdigit() and int(hora) < 6 and "@" in str(r.get("por", "")):
            madrugada += 1
    linhas.append("Por pessoa: " + (", ".join(f"{k} {n}" for k, n in sorted(por_pessoa.items(), key=lambda x: -x[1])) or "nenhum"))
    linhas.append("Por ação (total / sem sucesso): " + ("; ".join(
        f"{k} {n}" + (f" / {e}" if e else "") for k, (n, e) in sorted(por_acao.items(), key=lambda x: -x[1][0])[:25]) or "nenhuma"))
    linhas.append(f"Eventos de pessoas entre 0h e 6h: {madrugada}.")
    dias = s.get("por_dia", [])[-31:]
    if dias:
        linhas.append("Eventos por dia: " + ", ".join(f"{d[8:10]}/{d[5:7]} {n}" for d, n in dias))
    atencao = [r for r in todos if r.get("resultado") != "sucesso" or r.get("criticidade") == "critico"][:30]
    linhas.append(f"\nEventos que pedem atenção (falhas, negados e críticos; até 30, mais recentes primeiro): {len(atencao) or 'nenhum'}")
    for r in atencao:
        erro = (r.get("detalhes") or {}).get("erro") if isinstance(r.get("detalhes"), dict) else ""
        linhas.append(f"- nº {r.get('seq')} · {_br(r.get('em'))} · {r.get('acao_rotulo')} · "
                      f"{auditoria.RESULTADOS.get(r.get('resultado'), r.get('resultado'))} · "
                      f"{auditoria.CRITICIDADES.get(r.get('criticidade'), '')} · por {quem(r)}"
                      + (f" · erro: {_sem_pessoa(erro)[:120]}" if erro else ""))
    linhas.append("\nÚltimos eventos (até 15):")
    for r in todos[:15]:
        linhas.append(f"- nº {r.get('seq')} · {_br(r.get('em'))} · {r.get('acao_rotulo')} · "
                      f"{auditoria.RESULTADOS.get(r.get('resultado'), r.get('resultado'))} · por {quem(r)}")
    return _cortar("Resumo da tela Auditoria (dados reais do sistema agora; sem alvo, detalhes nem IP):\n" + "\n".join(linhas))


def perguntar(usuario, mensagens, contexto=None, nome_tela="novo", resumo_tela=""):
    """Devolve a resposta da IA para a última pergunta do histórico, levando em conta a tela aberta."""
    if not ativo():
        raise ErroAssistente("O assistente de IA não está configurado (GROQ_API_KEY no .env).", 503)
    mensagens = _limpar_historico(mensagens)
    _conferir_limite(usuario)
    sistema = instrucoes() + "\n\nA pessoa está agora nesta tela:\n" + tela(nome_tela)["descricao"]
    if nome_tela == "novo":
        resumo_tela = _contexto(contexto)
        if resumo_tela:
            resumo_tela = "O que está preenchido agora no formulário:\n" + resumo_tela
    if resumo_tela:
        sistema += "\n\n" + resumo_tela
    resposta = _groq(sistema, mensagens)
    if not resposta:
        raise ErroAssistente("A IA não devolveu resposta. Reformule a pergunta.")
    return resposta
