FROM node:22-alpine
WORKDIR /app
COPY server.mjs .
USER node
CMD ["node", "--max-old-space-size=96", "server.mjs"]
