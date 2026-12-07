import logging

from factgenie import campaign_config
from factgenie.annotations import AnnotationModelFactory
from factgenie.prompting import extra_fields
from factgenie.prompting import transforms as t
from factgenie.prompting.strategies import SequentialStrategy, register_llm_eval

logger = logging.getLogger("factgenie")


@register_llm_eval(name="sentence_split")
class SentenceSplitAnnotationStrategy(SequentialStrategy):
    def get_transform_sequence(self) -> list[t.Transform]:
        TEXT = SequentialStrategy.TEXT
        PART = "part"
        PROMPT = "annotation_prompt"
        ANNOTATION_RESPONSE = "annotation_response"
        ANNOTATIONS = SequentialStrategy.ANNOTATIONS
        THINKING_TRACE = "thinking_trace"

        annotation_span_categories = self.config["annotation_span_categories"]
        annotation_overlap_allowed = self.config.get("annotation_overlap_allowed", False)
        annotation_granularity = self.config.get("annotation_granularity", "words")
        span_matching = self.config.get("span_matching", "exact")
        with_reason = self.extra_args.get("with_reason", True)
        # the judge may attach preset codes to a span; what is dropped of them goes to the record's metadata
        with_presets = campaign_config.llm_asks_presets(self.config)
        presets_problems = SequentialStrategy.PRESETS_PROBLEMS if with_presets else None
        output_validation_model = AnnotationModelFactory.get_output_model(with_reason, with_presets=with_presets)

        sequence = [
            # 1. Split sentences
            t.SentenceSplit(TEXT, PART),
            t.Log(text="Sentences: ", field=PART),
            # 2. Ask prompt.
            t.ApplyTemplate(self.config["prompt_template"], PROMPT),
            t.Log(text="Prompt: ", field=PROMPT, log_level="debug"),
            t.AskPrompt(PROMPT, ANNOTATION_RESPONSE, reasoning_field=THINKING_TRACE),
            # 3. Parse annotations.
            t.Unify(annotation_fields=[ANNOTATION_RESPONSE], join_strings_by=t.join_string_long),
            t.ParseAnnotations(
                ANNOTATION_RESPONSE,
                ANNOTATIONS,
                annotation_span_categories,
                annotation_overlap_allowed,
                output_validation_model,
                annotation_granularity,
                span_matching,
                presets_problems,
                SequentialStrategy.SPAN_PROBLEMS,
            ),
        ]
        # the sentences are asked about one by one, so the follow-up is a separate question that repeats the context
        sequence += extra_fields.steps(self.config, None, ANNOTATION_RESPONSE)
        sequence.append(
            t.Metadata(
                [PROMPT, THINKING_TRACE]
                + ([presets_problems] if presets_problems else [])
                + [SequentialStrategy.SPAN_PROBLEMS]
                + extra_fields.metadata_fields(self.config)
            )
        )
        return sequence
