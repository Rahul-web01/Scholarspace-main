package com.scholarspace.search;

import static org.assertj.core.api.Assertions.assertThat;

import com.scholarspace.search.embed.QueryEncoder;
import com.scholarspace.search.search.SearchResponse;
import com.scholarspace.search.search.SearchService;
import com.scholarspace.search.web.SearchController;
import java.util.Locale;
import java.util.Random;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.jdbc.core.JdbcTemplate;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

/**
 * Runs the API against real Postgres with pgvector (Testcontainers): Flyway creates the schema, then full-text,
 * vector and hybrid search, the two-per-file limit and the syllabus weighting are checked on a small data set.
 * A made-up question encoder (topic word vectors) stands in for bge, so the test needs no model download.
 * Skipped when Docker isn't available.
 */
@Testcontainers(disabledWithoutDocker = true)
@SpringBootTest(properties = {"search.vector-weight=0.5", "admin.token=test-token"})
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class SearchApiIntegrationTest {

    @Container
    @ServiceConnection
    static PostgreSQLContainer postgres = new PostgreSQLContainer(
            DockerImageName.parse("pgvector/pgvector:pg17").asCompatibleSubstituteFor("postgres"));

    @Autowired
    JdbcTemplate jdbc;
    @Autowired
    SearchService search;
    @Autowired
    SearchController controller;

    /** Mean of the known words' vectors, normalised: a tiny stand-in for bge. */
    @TestConfiguration
    static class FakeEncoderConfig {
        @Bean
        @Primary
        QueryEncoder fakeEncoder() {
            return q -> {
                java.util.List<Integer> ids = new java.util.ArrayList<>();
                for (String w : q.toLowerCase(Locale.ROOT).split("[^a-z]+")) {
                    int i = java.util.Arrays.asList(WORDS).indexOf(w);
                    if (i >= 0) ids.add(i);
                }
                return ids.isEmpty() ? null : mean(ids.stream().mapToInt(Integer::intValue).toArray());
            };
        }
    }

    static final String[] WORDS = {"cpu", "scheduling", "process", "round", "robin", "dispatcher", "normalization",
            "database", "relation", "monetary", "policy", "inflation"};

    /** Word vectors: scheduling words share one direction, database words another, economics a third. */
    static float[] wordVector(int w, Random rng) {
        float[] base = new float[384];
        int topic = w < 6 ? 0 : w < 9 ? 1 : 2;
        for (int k = 0; k < 384; k++) {
            base[k] = (k % 3 == topic ? 1f : 0f) + (float) rng.nextGaussian() * 0.1f;
        }
        return base;
    }

    static String literal(float[] v) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < v.length; i++) sb.append(i == 0 ? "" : ",").append(v[i]);
        return sb.append("]").toString();
    }

    static float[] mean(int... words) {
        Random rng = new Random(1);
        float[][] all = new float[WORDS.length][];
        for (int i = 0; i < WORDS.length; i++) all[i] = wordVector(i, rng);
        float[] acc = new float[384];
        for (int w : words) for (int k = 0; k < 384; k++) acc[k] += all[w][k];
        double n = 0;
        for (float x : acc) n += x * x;
        for (int k = 0; k < 384; k++) acc[k] /= (float) Math.sqrt(n);
        return acc;
    }

    @BeforeAll
    void data() {
        jdbc.update("INSERT INTO files VALUES ('f-os','os','Operating Systems','B.Tech','OS Notes','notes'), "
                + "('f-syl','os','Operating Systems','B.Tech','OS Syllabus','syllabus'), "
                + "('f-db','dbms','DBMS','B.Tech','DBMS Notes','notes'), ('f-eco','econ','Economics','BBA','Money','notes')");
        Object[][] chunks = {
                {1, "f-os", 14, "CPU scheduling is the process of choosing which process runs next. Round robin is a preemptive scheduling algorithm used by the dispatcher.", mean(0, 1, 2, 3, 4, 5)},
                {2, "f-os", 15, "Round robin scheduling gives every process a fixed time slice on the CPU before the dispatcher moves on.", mean(0, 1, 2, 3, 4, 5)},
                {3, "f-os", 16, "Scheduling criteria include CPU utilisation and waiting time for each process in round robin scheduling.", mean(0, 1, 2, 3, 4)},
                {4, "f-syl", 1, "Unit 2 topics: CPU scheduling, round robin, process scheduling, dispatcher.", mean(0, 1, 2, 5)},
                {5, "f-db", 7, "Normalization is the process of organising a database relation to reduce redundancy.", mean(6, 7, 8)},
                {6, "f-eco", 2, "Monetary policy is how the central bank controls money supply and inflation.", mean(9, 10, 11)},
        };
        for (Object[] c : chunks) {
            jdbc.update("INSERT INTO chunks (id, file_id, page, text, label, ocr, quality, embedding) "
                    + "VALUES (?, ?, ?, ?, 'label', false, 0.95, ?::vector)", c[0], c[1], c[2], c[3], literal((float[]) c[4]));
        }
        // the same statistics the nightly sync writes for BM25
        jdbc.update("INSERT INTO term_stats SELECT word, ndoc FROM ts_stat('SELECT tsv FROM chunks')");
        jdbc.update("INSERT INTO sync_state SELECT 'n_docs', count(*)::text FROM chunks "
                + "UNION ALL SELECT 'avg_len', avg(length(tsv))::text FROM chunks");
    }

    @Test
    void fullTextFindsTheRightNotesWithKeyPoints() {
        SearchResponse r = search.search("What is normalization in DBMS?", null, SearchService.Mode.FULLTEXT);
        assertThat(r.results().get(0).title()).isEqualTo("DBMS Notes");
        assertThat(r.results().get(0).url()).isEqualTo("https://drive.google.com/file/d/f-db/view");
        assertThat(r.keyPoints()).isNotEmpty();
    }

    @Test
    void bm25PrefersRareWords() {
        // "process" is in five passages, "normalization" in one: the DBMS passage must win
        var hits = search.search("process normalization", null, SearchService.Mode.FULLTEXT);
        assertThat(hits.results().get(0).title()).isEqualTo("DBMS Notes");
    }

    @Test
    void atMostTwoPassagesPerFileAndSyllabusLast() {
        SearchResponse r = search.search("cpu scheduling round robin process", null, SearchService.Mode.HYBRID);
        assertThat(r.results().stream().filter(x -> x.fileId().equals("f-os")).count()).isEqualTo(2);
        assertThat(r.results().get(r.results().size() - 1).title()).isEqualTo("OS Syllabus");
    }

    @Test
    void vectorSearchFindsMeaningWithoutSharedWords() {
        // "dispatcher" is a scheduling word; no economics or database passage should come first
        SearchResponse r = search.search("dispatcher", null, SearchService.Mode.VECTOR);
        assertThat(r.results().get(0).subjectId()).isEqualTo("os");
    }

    @Test
    void subjectFilterAndBadInput() {
        SearchResponse r = search.search("process", "dbms", SearchService.Mode.HYBRID);
        assertThat(r.results()).allMatch(x -> x.subjectId().equals("dbms"));
        assertThat(controller.search("a", null, "", "hybrid").getStatusCode().value()).isEqualTo(400);
    }

    @Test
    void answerIsNullWithoutKeys() {
        var res = controller.search("cpu scheduling", null, "1", "hybrid");
        assertThat(((SearchResponse) res.getBody()).answer()).isNull();
    }
}
