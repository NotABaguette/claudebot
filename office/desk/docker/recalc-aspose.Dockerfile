# X3 Aspose.Cells recalculation worker (desk.xlsx.recalc.AsposeRecalculator / AsposeTracer).
#
# Build:  docker build -f office/desk/docker/recalc-aspose.Dockerfile -t desk-recalc-aspose office/desk
# The licence is never baked into the image: mount it read-only and point DESK_ASPOSE_LICENSE at it,
#   docker run --rm --network none --read-only --tmpfs /tmp:rw,size=2g --memory 2g --pids-limit 256 \
#     --cap-drop ALL --security-opt no-new-privileges \
#     -v /etc/desk/Aspose.Cells.lic:/run/secrets/aspose.lic:ro desk-recalc-aspose ...
# Without a licence the adapter reports itself unavailable (evaluation mode is refused by default).
#
# Aspose.Cells for Python via .NET is pinned; bump ASPOSE_VERSION deliberately and run the `aspose`
# marked tests (uv run pytest -m aspose) with the licence mounted.

FROM python:3.12-slim-bookworm

ARG ASPOSE_VERSION=25.11.0
ARG UV_VERSION=0.7.2

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    DESK_ASPOSE_LICENSE=/run/secrets/aspose.lic \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=0 \
    UV_LINK_MODE=copy

# .NET runtime dependencies of aspose-cells-python (ICU, GDI+ for rendering paths, fonts)
RUN apt-get update \
 && apt-get install -y --no-install-recommends libicu72 libgdiplus libfontconfig1 fonts-dejavu-core \
      fonts-noto-core \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "uv==${UV_VERSION}"

RUN useradd --create-home --uid 10001 recalc
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY desk ./desk
RUN uv sync --frozen --no-dev --extra xlsx \
 && uv pip install --python /app/.venv/bin/python "aspose-cells-python==${ASPOSE_VERSION}" \
 && chown -R recalc /app

USER recalc
# Fails the build if the library cannot be imported (the licence is checked at run time).
RUN /app/.venv/bin/python -c "import aspose.cells as ac; print('Aspose.Cells', ac.CellsHelper.get_version())"

ENTRYPOINT ["/app/.venv/bin/python"]
