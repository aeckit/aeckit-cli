from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict
from aeclib.occupancy.constants import SpaceFunction, AreaBasis

class aeckitBaseModel(BaseModel):
    """Base model that allows extra fields for 'schema-less' flexibility."""
    model_config = ConfigDict(extra='allow')

class Space(aeckitBaseModel):
    """Represents a space/room within a building."""
    id: str
    name: str
    function: Optional[SpaceFunction] = None
    area: Optional[float] = None
    area_basis: Optional[AreaBasis] = Field(default=AreaBasis.GROSS, alias="areaBasis")

class Level(aeckitBaseModel):
    """Represents a floor level within a building."""
    id: str
    name: str
    elevation: Optional[float] = None
    spaces: List[Space] = Field(default_factory=list)

class Building(aeckitBaseModel):
    """The Single Source of Truth for an AEC project."""
    id: str
    name: str
    address: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    levels: Optional[List[Level]] = None
    metadata: Optional[Dict[str, Any]] = None
