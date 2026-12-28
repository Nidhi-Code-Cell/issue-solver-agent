# The Issue Solver web app: a static build served by an unprivileged nginx (see DEPLOYMENT.md).
#
# Build from the repository root:  docker build -f docker/web/Dockerfile -t issue-solver-web .
#
# VITE_API_BASE_URL is baked into the JavaScript at build time (Vite replaces it, there is no
# runtime setting). It is the address the BROWSER uses to reach the API, so it is almost never an
# internal container name. Changing it means building the image again.

# --- build ---------------------------------------------------------------------------------
FROM node:24-slim AS build
WORKDIR /web

# Dependencies first, so editing the source does not download them again.
COPY web/package.json web/package-lock.json ./
RUN npm ci

COPY web/ ./
ARG VITE_API_BASE_URL=http://localhost:8000
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
RUN npm run build

# --- serve ---------------------------------------------------------------------------------
# The "unprivileged" nginx runs as a normal user and listens on 8080, so it needs no privileges.
FROM nginxinc/nginx-unprivileged:stable-alpine
COPY docker/web/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /web/dist /usr/share/nginx/html

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/"]
