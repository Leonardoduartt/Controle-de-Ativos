# Imagem base fixada por digest (Python 3.12.16, Debian 13 trixie): o build não muda sozinho de um dia para o
# outro. Para atualizar: docker buildx imagetools inspect python:3.12-slim, troque tag e digest e teste.
FROM python:3.12.16-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
# Fontes do modelo: Arial/Verdana/Times (pacote da Microsoft, repositório "contrib")
# e Carlito (métricas iguais às do Calibri). Sem elas o layout do PDF muda.
RUN sed -i 's/^Components: main$/Components: main contrib/' /etc/apt/sources.list.d/debian.sources \
    && echo "ttf-mscorefonts-installer msttcorefonts/accepted-mscorefonts-eula select true" | debconf-set-selections \
    && apt-get update && apt-get install -y --no-install-recommends \
       libreoffice-writer fonts-dejavu fonts-crosextra-carlito ttf-mscorefonts-installer \
    && fc-cache -f && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
# versões exatas e hashes conferidos: um pacote adulterado no PyPI (ou no caminho) derruba o build
RUN pip install --no-cache-dir --require-hashes -r requirements.txt && pip check
COPY . .
# Usuário dedicado, sem shell e sem pasta pessoal. No servidor o docker-compose.yml troca o uid/gid pelo do
# usuário de sistema "termo-ativos" (dono de saida/ e secrets/; o atualizar.sh preenche APP_UID/APP_GID).
# HOME em /tmp porque esse usuário não tem pasta pessoal (o LibreOffice precisa de uma).
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin app
ENV HOST=0.0.0.0 PORT=5000 HOME=/tmp
USER app:app
EXPOSE 5000
CMD ["python", "app.py"]
