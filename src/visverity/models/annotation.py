
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

class AnnotationType(StrEnum):
    """Enumeration of supported annotation types.
    
    Attributes:
        BBOX: Represents a bounding box annotation.
        MASK: Represents a mask annotation.
        POLYGON: Represents a polygon annotation.
    """
    BBOX = "bbox"
    MASK = "mask"
    POLYGON = "polygon"
    

@dataclass
class Annotation:
    """
    Base class for annotations.
    
    Attributes:
        id (int): The unique identifier of the annotation.
        image_id (int): The identifier of the image this annotation belongs to.
        annotation_type (AnnotationType): The type of the annotation (e.g., BBOX, MASK).
    """
    id: int
    image_id: int
    annotation_type: AnnotationType
    

@dataclass
class BBoxAnnotation(Annotation):
    """
    Bounding box annotation.
    
    Attributes:
        category_id (int): The category ID of the object.
        bbox (list[float]): The bounding box coordinates [x, y, width, height].
        area (float): The area of the bounding box.
        iscrowd (bool): Whether the object is a crowd.
        score (float | None): The confidence score of the annotation.
    """
    category_id: int
    bbox: list[float] 
    area: float
    iscrowd: bool = False

    score: float | None = None

    def __post_init__(self):
        self.annotation_type = AnnotationType.BBOX

@dataclass
class MaskAnnotation(Annotation):
    """
    Mask annotation.
    
    Attributes:
        category_id (int): The category ID of the object.
        segmentation (dict[str, Any]): The segmentation mask.
        area (float): The area of the mask.
        iscrowd (bool): Whether the object is a crowd.
        score (float | None): The confidence score of the annotation.
    """
    category_id: int
    segmentation: dict[str, Any]
    area: float
    iscrowd: bool = False

    score: float | None = None

    def __post_init__(self):
        self.annotation_type = AnnotationType.MASK

@dataclass
class PolygonAnnotation(Annotation):
    """
    Polygon annotation.
    
    Attributes:
        category_id (int): The category ID of the object.
        segmentation (list[list[float]]): The polygon segmentation coordinates.
        area (float): The area of the polygon.
        iscrowd (bool): Whether the object is a crowd.
        score (float | None): The confidence score of the annotation.
    """
    category_id: int
    segmentation: list[list[float]] 
    area: float
    iscrowd: bool = False

    score: float | None = None

    def __post_init__(self):
        self.annotation_type = AnnotationType.POLYGON


