# Requires Python 3.13 and acapy-agent 1.8.0 (see uv.lock)
FROM ghcr.io/openwallet-foundation/acapy-agent:py3.13-1.8.0
#FROM acapy-vcdm
# FROM acapy:dev

RUN mkdir -p src/acapy_did_indy && touch src/acapy_did_indy/__init__.py

ADD pyproject.toml README.md uv.lock ./
RUN pip install -e .

ADD src/acapy_did_indy/ src/acapy_did_indy/
