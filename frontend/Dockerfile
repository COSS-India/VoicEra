FROM node:26-slim

WORKDIR /app

COPY package.json package-lock.json ./
ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
RUN npm ci --omit=dev

COPY . .

# All of these are fixed at build time: NEXT_PUBLIC_* are inlined, and `next build`
# writes the rewrites (with the proxy targets) into its manifest. Changing a proxy
# target on a running container does nothing; rebuild with the build arg instead.
ARG NEXT_PUBLIC_API_URL=/api/v1
ARG RUNTIME_PROXY_TARGET=http://runtime:7860

ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV API_PROXY_TARGET=http://api:8000
ENV RUNTIME_PROXY_TARGET=$RUNTIME_PROXY_TARGET

RUN npm run build

EXPOSE 3000

CMD ["npm", "run", "start"]
