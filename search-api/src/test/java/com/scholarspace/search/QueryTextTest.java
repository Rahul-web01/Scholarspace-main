package com.scholarspace.search;

import static org.assertj.core.api.Assertions.assertThat;

import com.scholarspace.search.text.QueryText;
import java.util.List;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;

class QueryTextTest {
    @Test
    void termsDropStopwordsAndDuplicates() {
        assertThat(QueryText.terms("What is the difference between TCP and TCP/IP?")).containsExactly("tcp", "ip");
    }

    @Test
    void termsKeepAtMost16() {
        String q = String.join(" ", IntStream.range(0, 30).mapToObj(i -> "word" + i).toList());
        assertThat(QueryText.terms(q)).hasSize(16);
    }

    @Test
    void stemMatchesPython() {
        assertThat(QueryText.stem("normalization")).isEqualTo("normal");
        assertThat(QueryText.stem("scheduling")).isEqualTo("schedul");
        assertThat(QueryText.stem("bus")).isEqualTo("bus");
    }

    @Test
    void sentencesSplitOnStopsBulletsAndLines() {
        assertThat(QueryText.sentences("Paging is a scheme. Segmentation differs.\n• Bullet one • Bullet two"))
                .containsExactly("Paging is a scheme.", "Segmentation differs.", "Bullet one", "Bullet two");
    }

    @Test
    void definitionsScoreHigher() {
        List<String> stems = List.of("deadlock");
        assertThat(QueryText.sentenceScore("Deadlock is a state where processes wait forever.", stems))
                .isGreaterThan(QueryText.sentenceScore("Deadlock happens in operating systems often enough.", stems));
    }

    @Test
    void readableRejectsNumbers() {
        assertThat(QueryText.readable("Normalization is the process of organising data to reduce redundancy in tables.")).isTrue();
        assertThat(QueryText.readable("12 34 56 78 90 | 1.2 | 3.4 | 5.6 | 7.8")).isFalse();
    }

    @Test
    void snippetGrowsAroundBestSentence() {
        var s = QueryText.snippetAround(List.of("First sentence here.", "Second one.", "Best sentence.", "Fourth one.", "Fifth one."), 2);
        assertThat(s.text()).contains("Best sentence.");
        assertThat(s.lo()).isZero();
        assertThat(s.hi()).isEqualTo(4);
    }
}
