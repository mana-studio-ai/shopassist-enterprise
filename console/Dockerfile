FROM node:24-alpine AS build
WORKDIR /app
COPY console/package*.json ./
RUN npm ci
COPY console/ ./
RUN npm run build
FROM nginx:alpine
RUN apk upgrade --no-cache
COPY --from=build /app/dist /usr/share/nginx/html
COPY console/docker-config.json /usr/share/nginx/html/config.json
EXPOSE 80
