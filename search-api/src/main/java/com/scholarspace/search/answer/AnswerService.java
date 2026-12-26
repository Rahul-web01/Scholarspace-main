package com.scholarspace.search.answer;

import com.scholarspace.search.search.SearchResponse;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * A short answer written from the top five passages, citing them as [1]..[5]. Tries Groq, then Gemini (both
 * OpenAI-compatible). Returns null when no key is set, every provider fails, or the answer cites no real
 * passage, so the site falls back to the extractive key points and the feature never breaks.
 */
@Service
public class AnswerService {
    private static final Logger log = LoggerFactory.getLogger(AnswerService.class);
    private static final Pattern CITE = Pattern.compile("\\[(\\d+)]");
    private static final Pattern LEAD_IN = Pattern.compile("^(here (is|are)|sure|okay|certainly)\\b[^\\n]*:\\s*\\n+",
            Pattern.CASE_INSENSITIVE);
    static final String SYSTEM = "You help university students revise. Answer ONLY from the numbered passages from "
            + "their notes. Write 3-6 short sentences or bullet points in simple English. After every fact add the "
            + "number of the passage it came from in square brackets, like [2]. If the passages do not answer the "
            + "question, reply exactly: NOT_IN_NOTES";

    /** Sends a chat request; replaceable in tests. */
    public interface ChatClient {
        String complete(String url, String key, Map<String, Object> body, Duration timeout) throws Exception;
    }

    record Provider(String name, String url, String key, String model) {
    }

    private final AnswerProperties props;
    private final ChatClient client;

    @Autowired
    public AnswerService(AnswerProperties props, JsonMapper json) {
        this(props, httpClient(json));
    }

    AnswerService(AnswerProperties props, ChatClient client) {
        this.props = props;
        this.client = client;
    }

    static ChatClient httpClient(JsonMapper json) {
        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();
        return (url, key, body, timeout) -> {
            HttpRequest req = HttpRequest.newBuilder(URI.create(url)).timeout(timeout)
                    .header("Content-Type", "application/json").header("Authorization", "Bearer " + key)
                    .POST(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(body))).build();
            HttpResponse<String> res = http.send(req, HttpResponse.BodyHandlers.ofString());
            if (res.statusCode() != 200) {
                throw new IllegalStateException("HTTP " + res.statusCode());
            }
            JsonNode node = json.readTree(res.body());
            return node.path("choices").path(0).path("message").path("content").asString();
        };
    }

    List<Provider> providers() {
        List<Provider> out = new ArrayList<>();
        if (props.groqKey() != null && !props.groqKey().isBlank()) {
            out.add(new Provider("groq", "https://api.groq.com/openai/v1/chat/completions", props.groqKey(),
                    props.groqModel()));
        }
        if (props.geminiKey() != null && !props.geminiKey().isBlank()) {
            out.add(new Provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                    props.geminiKey(), props.geminiModel()));
        }
        return out;
    }

    /** Keep an answer only if it cites a real passage; drop citations to passages that do not exist. */
    public static String clean(String text, Set<Integer> valid) {
        if (text == null || text.isBlank() || text.contains("NOT_IN_NOTES")) {
            return null;
        }
        // small models like to open with "Here are 3-6 short sentences:" - drop such a lead-in line
        text = LEAD_IN.matcher(text.strip()).replaceFirst("").strip();
        Set<Integer> cited = new HashSet<>();
        Matcher m = CITE.matcher(text);
        while (m.find()) {
            cited.add(Integer.parseInt(m.group(1)));
        }
        cited.retainAll(valid);
        if (cited.isEmpty()) {
            return null;
        }
        StringBuilder sb = new StringBuilder();
        m = CITE.matcher(text);
        while (m.find()) {
            m.appendReplacement(sb, valid.contains(Integer.parseInt(m.group(1))) ? "$0" : "");
        }
        m.appendTail(sb);
        String out = sb.toString();
        return out.length() > 2000 ? out.substring(0, 2000) : out;
    }

    static String sources(SearchResponse res, int count) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < count; i++) {
            SearchResponse.Result r = res.results().get(i);
            String text = res.texts().size() > i ? res.texts().get(i) : r.snippet();
            sb.append('[').append(r.n()).append("] ").append(r.title()).append(", page ").append(r.page())
                    .append(" (").append(r.subject()).append(")\n")
                    .append(text, 0, Math.min(1400, text.length())).append("\n\n");
        }
        return sb.toString();
    }

    public SearchResponse.Answer answer(String query, SearchResponse res) {
        int count = Math.min(5, res.results().size());
        if (count == 0) {
            return null;
        }
        Set<Integer> valid = new HashSet<>();
        res.results().subList(0, count).forEach(r -> valid.add(r.n()));
        Map<String, Object> userMsg = Map.of("role", "user",
                "content", "Passages:\n\n" + sources(res, count) + "Question: " + query);
        for (Provider p : providers()) {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("model", p.model());
            body.put("messages", List.of(Map.of("role", "system", "content", SYSTEM), userMsg));
            body.put("temperature", 0.2);
            body.put("max_tokens", 400);
            try {
                String text = clean(client.complete(p.url(), p.key(), body,
                        Duration.ofSeconds(props.timeoutSeconds())), valid);
                if (text != null) {
                    return new SearchResponse.Answer(text, p.name());
                }
            } catch (Exception e) { // rate limit, timeout, bad key: try the next provider, then fall back
                log.warn("answer from {} failed: {}", p.name(), e.toString());
            }
        }
        return null;
    }
}
