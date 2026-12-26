# Build: docker build -t scholarspace-search-api search-api
FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -B -q dependency:go-offline
COPY src src
RUN mvn -B -q -DskipTests package

# The question encoder (bge-small-en-v1.5, int8 ONNX, 34 MB), baked in so a cold start does not download it
FROM alpine:3.21 AS model
RUN apk add --no-cache curl && mkdir /model \
 && curl -fsSL -o /model/model.onnx https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/onnx/model_quantized.onnx \
 && curl -fsSL -o /model/tokenizer.json https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/tokenizer.json

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /src/target/search-api-*.jar app.jar
COPY --from=model /model /app/model
ENV EMBED_MODEL_DIR=/app/model
# Small free instances (512 MB): keep the heap modest; onnxruntime uses native memory outside the heap
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=60 -XX:+UseSerialGC"
EXPOSE 8080
CMD ["java", "-jar", "/app/app.jar"]
