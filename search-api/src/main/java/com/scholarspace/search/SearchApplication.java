package com.scholarspace.search;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

/** ScholarSpace search API: hybrid Postgres full-text + pgvector search over the notes, with cited answers. */
@SpringBootApplication
@ConfigurationPropertiesScan
public class SearchApplication {
    public static void main(String[] args) {
        SpringApplication.run(SearchApplication.class, args);
    }
}
