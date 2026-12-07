"""Refresh public GRCh38 variant annotations; never takes a patient report as input."""
import argparse
import csv
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pharmcat_reader import atomic_write

CPIC = "https://api.cpicpgx.org/v1/"
UCSC = "https://hgdownload.soe.ucsc.edu/goldenPath/hg38/database/cytoBand.txt.gz"
NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
DATA = Path(__file__).resolve().parent / "data"


def download(url):
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers={"User-Agent": "gongdb-project/1.0"}), timeout=45) as response:
                return response.read()
        except (URLError, TimeoutError, OSError) as exc:
            if isinstance(exc, HTTPError) and exc.code not in (408, 429, 500, 502, 503, 504):
                raise
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def pages(table, **params):
    offset = 0
    while True:
        query = urlencode(dict(params, limit=300, offset=offset))
        rows = json.loads(download(CPIC + table + "?" + query))
        if not isinstance(rows, list):
            raise ValueError(f"Invalid CPIC response for {table}")
        if not rows:
            break
        yield from rows
        offset += len(rows)


def build(data_dir):
    with (data_dir / "gene_notes_ko.csv").open(encoding="utf-8") as f:
        notes = list(csv.DictReader(f))
    gene_filter = "in.(" + ",".join(note["gene"] for note in notes) + ")"
    ids = ",".join(note["ncbi_id"] for note in notes)
    records = json.loads(download(NCBI + "?" + urlencode(dict(db="gene", id=ids, retmode="json"))))["result"]
    genes = {}
    for note in notes:
        record = records[note["ncbi_id"]]
        if str(record["uid"]) != note["ncbi_id"] or int(record["organism"]["taxid"]) != 9606:
            raise ValueError("NCBI gene mismatch: " + note["gene"])
        genes[note["gene"]] = {"summary_en": record.get("summary", ""), "chromosome": record.get("chromosome"),
                               "locations": {}, "frequencies": {}}

    bands = {}
    for line in gzip.decompress(download(UCSC)).decode().splitlines():
        chrom, start, end, band, _ = line.split("\t")
        bands.setdefault(chrom, []).append([int(start), int(end), band])
    if not bands.get("chr1"):
        raise ValueError("Missing UCSC hg38 bands")

    for row in pages("sequence_location", genesymbol=gene_filter, order="id",
                     select="genesymbol,position,dbsnpid,chromosomelocation,proteinlocation"):
        if row["position"] is not None:
            position = str(row["position"])
            genes[row["genesymbol"]]["locations"].setdefault(position, []).append(
                [row["dbsnpid"], row["chromosomelocation"], row["proteinlocation"]])

    for row in pages("population_frequency_view", genesymbol=gene_filter, population_group="eq.East Asian",
                     order="genesymbol,name", select="genesymbol,name,freq_weighted_avg,subjectcount"):
        if row["freq_weighted_avg"] is not None:
            genes[row["genesymbol"]]["frequencies"].setdefault(row["name"], {})["east"] = [
                row["freq_weighted_avg"], row["subjectcount"]]

    params = {"allele.genesymbol": gene_filter, "population.population": "ilike.*korea*",
              "order": "alleleid,population", "select":
              "frequency,allele!inner(name,genesymbol),population!inner(population,subjectcount,subjecttype,publication(pmid))"}
    for row in pages("allele_frequency", **params):
        allele, pop = row["allele"], row["population"]
        groups = genes[allele["genesymbol"]]["frequencies"].setdefault(allele["name"], {})
        groups.setdefault("studies", []).append([row["frequency"], pop["population"], pop["subjectcount"],
                                                pop["subjecttype"], (pop["publication"] or {}).get("pmid")])
    if not any(g["locations"] for g in genes.values()) or not any(g["frequencies"] for g in genes.values()):
        raise ValueError("Empty CPIC reference response")
    return {"assembly": "GRCh38", "retrieved": datetime.now(timezone.utc).date().isoformat(),
            "sources": [CPIC, UCSC, NCBI], "bands": bands, "genes": genes}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA)
    directory = parser.parse_args().data_dir
    path = directory / "variant_reference.json"
    try:
        data = build(directory)
        atomic_write(path, (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode())
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"참조자료 갱신 실패 · 기존 파일 보존: {exc}\n")
    print(f"{path} · {data['retrieved']} · {len(data['genes'])} genes")
