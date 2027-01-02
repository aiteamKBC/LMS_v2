"""Run the Hybrid RAG boundaries under the existing denied-network/DB runner."""
from pathlib import Path
import runpy
import sys

def main():
    BACKEND = Path(__file__).resolve().parents[1]
    # The assessment's isolated tokenizer is optional when requirements are installed.
    sys.path.insert(0,str(BACKEND/'tmp/hybrid-rag-tools'))
    sys.argv=[str(BACKEND/'scripts/test_studio_ai_no_db.py'),
        'studio_knowledge_index.tests','learner_api.studio_ai.knowledge.tests_no_db',
        'learner_api.studio_ai.tests','learner_api.studio_ai.tests_content',
        'learner_api.studio_ai.tests_education','learner_api.studio_ai.tests_intelligence',
        'learner_api.studio_ai.tests_recommendations','learner_api.test_reading_document_identity_no_db']
    runpy.run_path(sys.argv[0],run_name='__main__')


def load_tests(loader, tests, pattern):
    from scripts.studio_test_discovery import standalone_suite
    return standalone_suite(__file__)


if __name__ == '__main__':
    main()
