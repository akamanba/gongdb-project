import re


TRIAL_API = "https://clinicaltrials.gov/api/v2/studies"
TRIAL_SITE = "https://clinicaltrials.gov/study/"
PAPER_API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
PUBMED_API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
PAGE_SIZE = 100
TRIAL_LIMIT = 8
FULL_TEXT_LIMIT = 3
REQUEST_TIMEOUT = 8
DISEASE_ALIASES = {
    "당뇨병": "diabetes", "제2형 당뇨병": "type 2 diabetes",
    "t2dm": "type 2 diabetes", "t1dm": "type 1 diabetes",
    "high blood pressure": "hypertension",
}

AGE_GROUP = re.compile(
    r"(?<![\d.])(?:"
    r"(?:aged?\s+|(?:participants|patients)\s+)(?P<age_min>\d{1,3})"
    r"\s*(?:to\s*<?|[-–−])\s*(?P<age_max>\d{1,3})\b(?:\s*(?:years?|y)\b)?"
    r"|(?P<range_min>\d{1,3})\s*(?P<separator>to\s*<?|[-–−])\s*"
    r"(?P<range_max>\d{1,3})\s*(?:years?|y)\b"
    r"|(?P<exclusive_min>\d{1,3})\s*to\s*<\s*(?P<exclusive_max>\d{1,3})(?![\d.])"
    r"|(?P<operator>≥|<=|≤|>=|<|>)\s*(?P<cutoff>\d{1,3})(?![\d.])(?:\s*(?:years?|y)\b)?"
    r"|(?P<word_cutoff>\d{1,3})\s*(?:years?(?:\s+old|\s+of\s+age)?|y)\s+"
    r"(?P<direction>or (?:older|younger)|and (?:older|over|above|younger|under|below))"
    r"|(?P<prefix>younger than|older than|at least|under)\s+(?P<prefix_cutoff>\d{1,3})"
    r"(?:\s*(?:years?|y)\b)?)",
    re.IGNORECASE,
)
AGE_CONTEXT = re.compile(r"\b(?:ag(?:e|ed|es|ing)|years? old|years of age|younger|older)\b", re.I)
EFFECT = re.compile(
    r"\b(?P<kind>hazard ratio|risk ratio|odds ratio|mean difference|risk difference|HR|RR|OR)"
    r"\s*(?:was|of|=|:)?\s*(?P<estimate>[−-]?\d+(?:\.\d+)?)\s*[,;]?\s*"
    r"(?:[\[(]\s*|(?=\d+(?:\.\d+)?\s*%\s*(?:CI|confidence interval)))"
    r"(?:(?P<level>\d+(?:\.\d+)?)\s*%\s*(?:CI|confidence interval)\s*[:,]?\s*)?"
    r"(?P<low>[−-]?\d+(?:\.\d+)?)\s*(?:[-–−,]|to)\s*(?P<high>[−-]?\d+(?:\.\d+)?)(?!\d|\.\d)",
    re.I,
)
PARTICIPANTS = re.compile(r"^\s*\(\s*n\s*=\s*([\d,]+)\s*\)", re.I)
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!(?i:\bvs\.))\s+(?=[A-Z])|\n+")
SAFETY_ENDPOINT = re.compile(r"\b(?:serious adverse events?|(?:discontinu\w*|withdraw\w*)\s+(?:due to|because of)\s+(?:an?\s+)?adverse events?)\b", re.I)
ADVERSE_WITHDRAWAL = re.compile(r"\b(?:adverse events?|side effects?|toxicity)\b", re.I)
