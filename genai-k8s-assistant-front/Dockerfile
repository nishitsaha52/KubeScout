# Step 1: Build React app
FROM node:18-alpine AS builder

WORKDIR /app

COPY package*.json ./

# ✅ FIX: avoid thread crash
RUN npm install --no-audit --no-fund

COPY . .

# ✅ safer build
RUN npm run build

# Step 2: Serve with nginx
FROM nginx:alpine

COPY --from=builder /app/build /usr/share/nginx/html

COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
