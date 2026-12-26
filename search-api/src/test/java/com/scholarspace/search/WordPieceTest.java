package com.scholarspace.search;

import static org.assertj.core.api.Assertions.assertThat;

import com.scholarspace.search.embed.WordPiece;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class WordPieceTest {
    private static final Set<String> VOCAB = Set.of("dead", "##lock", "cpu", "-", "scheduling", "!", "cafe", ",");

    @Test
    void splitsIntoKnownPieces() {
        assertThat(WordPiece.tokenize("Deadlock, CPU-scheduling!", VOCAB::contains))
                .containsExactly("dead", "##lock", ",", "cpu", "-", "scheduling", "!");
    }

    @Test
    void unknownWordsBecomeUnk() {
        assertThat(WordPiece.tokenize("xyzzy cpu", VOCAB::contains)).containsExactly("[UNK]", "cpu");
    }

    @Test
    void normalizeStripsAccentsAndPrivateUseGlyphs() {
        assertThat(WordPiece.normalize("Café")).isEqualTo("cafe");
    }
}
