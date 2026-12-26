package com.scholarspace.search.answer;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** Free LLM tiers for cited answers. Both keys are optional. */
@ConfigurationProperties("answer")
public record AnswerProperties(String groqKey, String groqModel, String geminiKey, String geminiModel,
                               int timeoutSeconds) {
    public AnswerProperties {
        if (timeoutSeconds <= 0) timeoutSeconds = 12;
    }
}
