# AMR Cockpit in a container: the page is built here, so the image needs no Node.js at run time.
#
#   docker run --rm -p 127.0.0.1:8960:8960 ghcr.io/yu-ken0207/amr-cockpit            # the simulated robot
#   docker run -d --network host -v amr-cockpit:/data ghcr.io/yu-ken0207/amr-cockpit  # a Kachaka: on the
#                                          # robot's network, to find it from Settings > Robot
#
# Zones, photos, records and the config file (/data/cockpit.toml) are kept in /data. ROS 2 robots run the cockpit
# next to their own ROS 2 install instead (see the README).

FROM node:22-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build:package

FROM python:3.12-slim
WORKDIR /src
COPY pyproject.toml LICENSE ./
COPY docs/pypi.md docs/pypi.md
COPY amr_cockpit/ amr_cockpit/
COPY --from=web /src/amr_cockpit/web/ amr_cockpit/web/
RUN pip install --no-cache-dir ".[kachaka,people,webrtc]" && rm -rf /src \
    && useradd --create-home --uid 1000 cockpit && mkdir /data && chown cockpit /data

USER cockpit
WORKDIR /home/cockpit
ENV AMR_COCKPIT_DATA=/data AMR_COCKPIT_CONFIG=/data/cockpit.toml PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8960
ENTRYPOINT ["amr-cockpit"]
# Open without sign-in to Docker's own networks: a browser on this machine reaches the container from Docker's
# gateway. Other machines still need a token. Until a robot is saved in Settings > Robot, it runs the simulated one.
CMD ["--allow", "127.0.0.0/8", "--allow", "172.16.0.0/12"]
