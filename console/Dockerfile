FROM node:22-alpine AS build
WORKDIR /app
COPY console/package*.json ./
RUN npm ci
COPY console/ ./
RUN npm run build
FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY console/docker-config.json /usr/share/nginx/html/config.json
EXPOSE 80
