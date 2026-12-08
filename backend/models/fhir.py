from typing import List, Optional
from pydantic import BaseModel, Field


class Extension(BaseModel):
    url: str
    valueString: Optional[str] = None
    valueDecimal: Optional[float] = None
    valueBoolean: Optional[bool] = None
    valueCode: Optional[str] = None


class Coding(BaseModel):
    system: Optional[str] = None
    version: Optional[str] = None
    code: Optional[str] = None
    display: Optional[str] = None
    userSelected: Optional[bool] = None
    extension: Optional[List[Extension]] = None


class CodeableConcept(BaseModel):
    coding: Optional[List[Coding]] = None
    text: Optional[str] = None


class Reference(BaseModel):
    reference: Optional[str] = None
    type: Optional[str] = None
    display: Optional[str] = None


class Meta(BaseModel):
    versionId: Optional[str] = None
    lastUpdated: Optional[str] = None
    profile: Optional[List[str]] = None


class Condition(BaseModel):
    resourceType: str = "Condition"
    id: Optional[str] = None
    meta: Optional[Meta] = None
    clinicalStatus: Optional[CodeableConcept] = None
    verificationStatus: Optional[CodeableConcept] = None
    category: Optional[List[CodeableConcept]] = None
    severity: Optional[CodeableConcept] = None
    code: CodeableConcept
    subject: Reference
    encounter: Optional[Reference] = None
    recordedDate: Optional[str] = None


# FHIR Parameters Resource for $translate responses
class ParameterPart(BaseModel):
    name: str
    valueString: Optional[str] = None
    valueBoolean: Optional[bool] = None
    valueCode: Optional[str] = None
    valueDecimal: Optional[float] = None
    valueCoding: Optional[Coding] = None
    part: Optional[List["ParameterPart"]] = None


class Parameter(BaseModel):
    name: str
    valueBoolean: Optional[bool] = None
    valueString: Optional[str] = None
    valueCode: Optional[str] = None
    valueCoding: Optional[Coding] = None
    part: Optional[List[ParameterPart]] = None


class Parameters(BaseModel):
    resourceType: str = "Parameters"
    parameter: List[Parameter] = Field(default_factory=list)


# FHIR ConceptMap Resource
class ConceptMapTarget(BaseModel):
    code: str
    display: Optional[str] = None
    equivalence: str = "equivalent"  # equivalent | wider | narrower | relatedto | unmatched
    comment: Optional[str] = None


class ConceptMapElement(BaseModel):
    code: str
    display: Optional[str] = None
    target: List[ConceptMapTarget] = Field(default_factory=list)


class ConceptMapGroup(BaseModel):
    source: str
    target: str
    element: List[ConceptMapElement] = Field(default_factory=list)


class ConceptMap(BaseModel):
    resourceType: str = "ConceptMap"
    id: str
    url: str
    version: str = "1.0.0"
    name: str
    title: str
    status: str = "active"
    experimental: bool = False
    publisher: str = "AYUSHBridge Working Group"
    description: Optional[str] = None
    sourceUri: Optional[str] = None
    targetUri: Optional[str] = None
    group: List[ConceptMapGroup] = Field(default_factory=list)
