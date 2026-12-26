package com.scholarspace.search;

import static org.assertj.core.api.Assertions.assertThat;

import com.scholarspace.search.answer.AnswerService;
import com.scholarspace.search.search.Scored;
import com.scholarspace.search.search.SearchService;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class RankingAndAnswerTest {
    @Test
    void rrfRewardsAgreement() {
        Map<Integer, Double> fused = SearchService.fuse(
                List.of(List.of(new Scored(1, 9), new Scored(2, 5)), List.of(new Scored(2, .9), new Scored(3, .8))),
                List.of(1.0, 1.0), 60);
        assertThat(fused.entrySet().stream().max(Map.Entry.comparingByValue()).get().getKey()).isEqualTo(2);
        assertThat(fused.get(2)).isCloseTo(1.0 / 62 + 1.0 / 61, org.assertj.core.data.Offset.offset(1e-12));
    }

    @Test
    void zeroWeightRankingAddsNothing() {
        Map<Integer, Double> fused = SearchService.fuse(List.of(List.of(new Scored(1, 9)), List.of(new Scored(2, .9))),
                List.of(1.0, 0.0), 60);
        assertThat(fused.get(2)).isZero();
    }

    @Test
    void cleanDropsUnknownCitations() {
        assertThat(AnswerService.clean("Round robin is preemptive [2][9].", Set.of(1, 2)))
                .isEqualTo("Round robin is preemptive [2].");
    }

    @Test
    void cleanDropsLeadInLine() {
        assertThat(AnswerService.clean("Here are 3-6 short sentences:\n\nPaging splits memory [1].", Set.of(1)))
                .isEqualTo("Paging splits memory [1].");
    }

    @Test
    void cleanRejectsUncitedAnswers() {
        assertThat(AnswerService.clean("Round robin is preemptive.", Set.of(1, 2))).isNull();
        assertThat(AnswerService.clean("NOT_IN_NOTES", Set.of(1))).isNull();
        assertThat(AnswerService.clean("Fake [7].", Set.of(1, 2))).isNull();
    }
}
