package com.scholarspace.search.embed;

import ai.onnxruntime.OnnxTensor;
import ai.onnxruntime.OrtEnvironment;
import ai.onnxruntime.OrtSession;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * bge-small-en-v1.5 (int8 ONNX, 34 MB) on onnxruntime, exactly like site/api/_rag/embed.py: instruction prefix,
 * WordPiece tokens wrapped in [CLS] .. [SEP] (at most 64), the [CLS] output normalised to length 1.
 * The model is loaded on first use; if it cannot be loaded, embed() returns null and search uses full-text only.
 */
@Component
public class BgeQueryEncoder implements QueryEncoder, AutoCloseable {
    public static final String QUERY_PREFIX = "Represent this sentence for searching relevant passages: ";
    public static final int QUERY_TOKENS = 64;
    static final String REPO = "https://huggingface.co/Xenova/bge-small-en-v1.5/resolve/main/";
    static final Map<String, String> FILES = Map.of("model.onnx", "onnx/model_quantized.onnx",
            "tokenizer.json", "tokenizer.json");
    private static final Logger log = LoggerFactory.getLogger(BgeQueryEncoder.class);

    private final Path modelDir;
    private final JsonMapper json;
    private volatile Loaded loaded;
    private volatile boolean failed;

    private record Loaded(OrtEnvironment env, OrtSession session, Map<String, Integer> vocab, boolean tokenTypes) {
    }

    public BgeQueryEncoder(@Value("${embedding.model-dir:/tmp/scholarspace-model}") String modelDir, JsonMapper json) {
        this.modelDir = Path.of(modelDir);
        this.json = json;
    }

    @Override
    public float[] embed(String query) {
        Loaded m = load();
        if (m == null) {
            return null;
        }
        long[] ids = inputIds(QUERY_PREFIX + query, m.vocab());
        long[][] idRow = {ids};
        long[][] mask = {new long[ids.length]};
        java.util.Arrays.fill(mask[0], 1L);
        try (OnnxTensor idT = OnnxTensor.createTensor(m.env(), idRow);
             OnnxTensor maskT = OnnxTensor.createTensor(m.env(), mask);
             OnnxTensor typeT = OnnxTensor.createTensor(m.env(), new long[1][ids.length])) {
            Map<String, OnnxTensor> feed = new HashMap<>();
            feed.put("input_ids", idT);
            feed.put("attention_mask", maskT);
            if (m.tokenTypes()) {
                feed.put("token_type_ids", typeT);
            }
            try (OrtSession.Result out = m.session().run(feed)) {
                float[][][] hidden = (float[][][]) out.get(0).getValue();
                return normalise(hidden[0][0]);
            }
        } catch (Exception e) {
            log.warn("question encoding failed: {}", e.toString());
            return null;
        }
    }

    /** [CLS] WordPiece tokens [SEP], at most QUERY_TOKENS ids. */
    static long[] inputIds(String text, Map<String, Integer> vocab) {
        List<String> tokens = WordPiece.tokenize(text, vocab::containsKey);
        List<String> kept = tokens.subList(0, Math.min(tokens.size(), QUERY_TOKENS - 2));
        long[] ids = new long[kept.size() + 2];
        ids[0] = vocab.get("[CLS]");
        for (int i = 0; i < kept.size(); i++) {
            ids[i + 1] = vocab.get(kept.get(i));
        }
        ids[ids.length - 1] = vocab.get("[SEP]");
        return ids;
    }

    static float[] normalise(float[] v) {
        double n = 0;
        for (float x : v) {
            n += x * x;
        }
        n = Math.sqrt(n);
        float[] out = new float[v.length];
        for (int i = 0; i < v.length; i++) {
            out[i] = (float) (v[i] / n);
        }
        return out;
    }

    private Loaded load() {
        if (loaded != null || failed) {
            return loaded;
        }
        synchronized (this) {
            if (loaded == null && !failed) {
                try {
                    download();
                    JsonNode vocabNode = json.readTree(modelDir.resolve("tokenizer.json").toFile()).path("model").path("vocab");
                    Map<String, Integer> vocab = new HashMap<>(vocabNode.size() * 2);
                    vocabNode.properties().forEach(e -> vocab.put(e.getKey(), e.getValue().asInt()));
                    OrtEnvironment env = OrtEnvironment.getEnvironment();
                    OrtSession.SessionOptions opts = new OrtSession.SessionOptions();
                    opts.setIntraOpNumThreads(2);
                    OrtSession session = env.createSession(modelDir.resolve("model.onnx").toString(), opts);
                    loaded = new Loaded(env, session, vocab, session.getInputNames().contains("token_type_ids"));
                    log.info("question encoder loaded from {}", modelDir);
                } catch (Exception e) {
                    failed = true;
                    log.warn("question encoder unavailable, using full-text search only: {}", e.toString());
                }
            }
            return loaded;
        }
    }

    private void download() throws IOException, InterruptedException {
        Files.createDirectories(modelDir);
        HttpClient http = HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NORMAL)
                .connectTimeout(Duration.ofSeconds(20)).build();
        for (Map.Entry<String, String> f : new ArrayList<>(FILES.entrySet())) {
            Path target = modelDir.resolve(f.getKey());
            if (Files.exists(target)) {
                continue;
            }
            HttpResponse<InputStream> res = http.send(HttpRequest.newBuilder(URI.create(REPO + f.getValue()))
                    .timeout(Duration.ofMinutes(5)).build(), HttpResponse.BodyHandlers.ofInputStream());
            if (res.statusCode() != 200) {
                throw new IOException("HTTP " + res.statusCode() + " for " + f.getValue());
            }
            Path part = modelDir.resolve(f.getKey() + ".part");
            try (InputStream in = res.body()) {
                Files.copy(in, part, StandardCopyOption.REPLACE_EXISTING);
            }
            Files.move(part, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    @Override
    public void close() throws Exception {
        if (loaded != null) {
            loaded.session().close();
        }
    }
}
