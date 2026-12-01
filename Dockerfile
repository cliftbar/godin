# odin's runtime image: the Go model and RSS ingester, QGIS (conda) for map renders, Hugo for site pages.
# Everything pinned: base images by digest, conda packages to the versions that ran on the old Nomad host
# (2026-11-30), Hugo by checksum.

# ── Go binaries ───────────────────────────────────────────────────────────────────────────────────────
FROM golang:1.27.4-bookworm@sha256:ce59b41415e2524ae99926fe1f37ce48ba8c194dcbd2a56a65436cdcefa2bd34 AS go
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY cmd ./cmd
COPY db ./db
COPY hurricane ./hurricane
COPY utilities ./utilities
RUN go vet ./db/... ./cmd/rss/... ./hurricane/... \
    && go test ./hurricane/... ./utilities/... \
    && CGO_ENABLED=0 go build -trimpath -o /out/godin ./cmd/odin \
    && CGO_ENABLED=0 go build -trimpath -o /out/rss ./cmd/rss

# ── Runtime ───────────────────────────────────────────────────────────────────────────────────────────
FROM condaforge/miniforge3:26.9.4-0@sha256:63d72eadf0ab73ee63bad8f5cfdfe1754530415b4aeba99e466e9a6f77ceec95

ARG HUGO_VERSION=0.88.1
ARG HUGO_SHA256=865ab9a930e0a9e4957e7dbfdf91c32847324f022e33271b5661d5717600bc2b

RUN apt-get update \
    && apt-get install -y --no-install-recommends git openssh-client ca-certificates wget \
         libgl1 libegl1 libglx-mesa0 libxkbcommon0 fontconfig \
    && wget -q -O /tmp/hugo.deb "https://github.com/gohugoio/hugo/releases/download/v${HUGO_VERSION}/hugo_extended_${HUGO_VERSION}_Linux-64bit.deb" \
    && echo "${HUGO_SHA256}  /tmp/hugo.deb" | sha256sum -c - \
    && apt-get install -y /tmp/hugo.deb \
    && rm -rf /tmp/hugo.deb /var/lib/apt/lists/*

COPY requirements/conda.yml /tmp/conda.yml
RUN mamba env create --quiet --file /tmp/conda.yml \
    && mamba clean --all --yes --quiet

WORKDIR /workspace
COPY --from=go /out/godin /out/rss ./bin/
COPY qgis ./qgis
COPY scripts ./scripts
# Runs as uid 1000 in the cluster: model output (data/), QGIS's style db and the site checkout are
# written under /workspace.
RUN mkdir -p data site-checkout && chown -R 1000:1000 /workspace

# Headless Qt for QGIS (no X server).
ENV QT_QPA_PLATFORM=offscreen \
    GOOGLE_APPLICATION_CREDENTIALS=/workspace/gcp-credentials.json \
    PYTHONUNBUFFERED=1 \
    ODIN_SITE_DIR=/workspace/site-checkout

# Activate the env for every command: conda-forge's qgis, gdal and proj set PYTHONPATH and their data
# paths in activation scripts, so putting the env on PATH isn't enough. exec keeps signals working.
RUN printf '#!/bin/sh\n. /opt/conda/etc/profile.d/conda.sh\nconda activate odin\nexec "$@"\n' > /usr/local/bin/odin-env \
    && chmod 755 /usr/local/bin/odin-env
ENTRYPOINT ["tini", "--", "/usr/local/bin/odin-env"]

ARG VERSION=dev
ENV ODIN_VERSION=$VERSION

CMD ["python", "scripts/godin_local.py"]
