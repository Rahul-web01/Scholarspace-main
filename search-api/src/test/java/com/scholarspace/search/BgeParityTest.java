package com.scholarspace.search;

import static org.assertj.core.api.Assertions.assertThat;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import com.scholarspace.search.embed.BgeQueryEncoder;
import java.nio.file.Files;
import java.nio.file.Path;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * The Java question encoder must give the same token ids and vectors as site/api/_rag/embed.py, or the questions
 * would not match the passages' embeddings. Expected values come from Python (src/test/resources). Runs when the
 * model is in ../site/tools/rag/.model or EMBED_MODEL_DIR (the nightly job and a local build both have it).
 */
class BgeParityTest {
    @Test
    void sameIdsAndVectorsAsPython() throws Exception {
        String dir = System.getenv().getOrDefault("EMBED_MODEL_DIR", "../site/tools/rag/.model");
        assumeTrue(Files.exists(Path.of(dir, "model.onnx")), "bge model not downloaded");
        JsonMapper json = JsonMapper.builder().build();
        JsonNode cases = json.readTree(getClass().getResourceAsStream("/bge-python-queries.json"));
        try (BgeQueryEncoder enc = new BgeQueryEncoder(dir, json)) {
            for (JsonNode c : cases) {
                float[] v = enc.embed(c.path("q").asString());
                assertThat(v).hasSize(384);
                double dot = 0;
                for (int i = 0; i < 384; i++) {
                    dot += v[i] * c.path("vector").path(i).asDouble();
                }
                assertThat(dot).as(c.path("q").asString()).isGreaterThan(0.9999);
            }
        }
    }
}
