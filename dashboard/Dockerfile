FROM node:22-bookworm-slim
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json .
RUN npm install --no-audit --no-fund
COPY . .
RUN npm run build
USER node
CMD ["npm","start","--","-H","0.0.0.0"]
