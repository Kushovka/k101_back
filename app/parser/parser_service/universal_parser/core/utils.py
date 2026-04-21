import pandas as pd
import spacy
import re

nlp = spacy.load("en_core_web_sm")

def extract_entities(text: str) -> dict:
    doc = nlp(text)
    return {
        "names": [ent.text for ent in doc.ents if ent.label_ == "PERSON"],
        "dates": [ent.text for ent in doc.ents if ent.label_ in ["DATE", "TIME"]],
        "emails": re.findall(r"\b[\w\.-]+@[\w\.-]+\.\w{2,4}\b", text),
        "phones": re.findall(r"\+?\d[\d\s\-\u2010-\u2015\u2212]{7,}\d", text)
    }

def add_header_if_missing(df: pd.DataFrame, ml_model=None):
    if df.columns[0].startswith("Unnamed") or df.columns[0] == 0:
        if ml_model:
            df.columns = ml_model.predict(df)
        else:
            df.columns = [f"column_{i}" for i in range(len(df.columns))]
    return df
