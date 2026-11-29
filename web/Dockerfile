# Esta etapa solo se construye al ejecutar las pruebas de la web.
FROM node:24-alpine AS test
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/tests/ ./tests/
USER node
CMD ["npm", "test"]

FROM nginxinc/nginx-unprivileged:stable-alpine AS runtime

COPY web/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY web/src/ /usr/share/nginx/html/

EXPOSE 8080
