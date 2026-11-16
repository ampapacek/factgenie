import logging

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
        output_validation_model = AnnotationModelFactory.get_output_model(with_reason)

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
            ),
        ]
        # the sentences are asked about one by one, so the follow-up is a separate question that repeats the context
        sequence += extra_fields.steps(self.config, None, ANNOTATION_RESPONSE)
        sequence.append(t.Metadata([PROMPT, THINKING_TRACE] + extra_fields.metadata_fields(self.config)))
        return sequence
