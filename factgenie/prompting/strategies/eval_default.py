import logging

from factgenie import campaign_config
from factgenie.annotations import AnnotationModelFactory
from factgenie.prompting import extra_fields
from factgenie.prompting import transforms as t
from factgenie.prompting.strategies import SequentialStrategy, register_llm_eval

logger = logging.getLogger("factgenie")


@register_llm_eval(name="default")
class StructuredAnnotationStrategy(SequentialStrategy):
    def get_transform_sequence(self) -> list[t.Transform]:
        TEXT = SequentialStrategy.TEXT
        PROMPT = "prompt"
        ANNOTATIONS_RAW = "annotations_raw"
        ANNOTATIONS = SequentialStrategy.ANNOTATIONS
        THINKING_TRACE = "thinking_trace"
        CONVERSATION = "conversation"

        system_msg = self.config.get("system_msg", None)
        starts_with = self.config.get("start_with", None)

        annotation_span_categories = self.config["annotation_span_categories"]
        annotation_overlap_allowed = self.config.get("annotation_overlap_allowed", False)
        annotation_granularity = self.config.get("annotation_granularity", "words")
        span_matching = self.config.get("span_matching", "exact")
        with_reason = self.extra_args.get("with_reason", True)
        # the judge may attach preset codes to a span; what is dropped of them goes to the record's metadata
        with_presets = campaign_config.llm_asks_presets(self.config)
        presets_problems = SequentialStrategy.PRESETS_PROBLEMS if with_presets else None
        with_occurence_index = self.extra_args.get("with_occurence_index", False)
        output_validation_model = AnnotationModelFactory.get_output_model(
            with_reason, with_occurence_index, with_presets=with_presets
        )

        # with extra fields the model is asked in a conversation, so that the follow-up continues it
        conversation = CONVERSATION if extra_fields.enabled(self.config) else None

        sequence = [
            # 1. Ask prompt.
            t.ApplyTemplate(self.config["prompt_template"], PROMPT),
            t.Log(text="Prompt: ", field=PROMPT, log_level="debug"),
            t.Log(text="Annotated text: ", field=TEXT),
            t.AskPrompt(
                PROMPT,
                ANNOTATIONS_RAW,
                system_msg,
                starts_with,
                completion_kwargs={"response_format": output_validation_model},
                reasoning_field=THINKING_TRACE,
                conversation_field=conversation,
            ),
            # 2. Parse annotations.
            t.ParseAnnotations(
                ANNOTATIONS_RAW,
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
        sequence += extra_fields.steps(self.config, conversation, ANNOTATIONS_RAW)
        sequence.append(
            t.Metadata(
                fields=[PROMPT, THINKING_TRACE]
                + ([presets_problems] if presets_problems else [])
                + [SequentialStrategy.SPAN_PROBLEMS]
                + extra_fields.metadata_fields(self.config)
            )
        )
        return sequence
