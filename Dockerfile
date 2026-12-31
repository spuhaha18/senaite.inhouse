# Pinned by digest: "edge" moves, and a validated system must not
FROM senaite/senaite@sha256:db0fe80977a320f8dec362e372b234c46310860f87350f171375fe491a18ea97

COPY . /home/senaite/senaitelims/src/senaite.inhouse
# Register the add-on without a buildout run, which would fetch newer packages
RUN sh src/senaite.inhouse/docker/register.sh
