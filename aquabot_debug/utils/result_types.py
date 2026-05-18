from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class TrafficLight(Enum):
    OK = "OK"
    WARN = "WARN"
    FAIL = "FAIL"
    SKIP = "SKIP"


@dataclass
class CheckResult:
    component: str
    check_name: str
    status: TrafficLight
    message: str = ""
    details: Dict[str, Any] = field(default_factory=dict)
    response_time_ms: float = 0.0
    exception: Optional[str] = None


@dataclass
class HealthReport:
    timestamp: str
    results: List[CheckResult] = field(default_factory=list)
    summary: Dict[str, int] = field(default_factory=dict)
    overall_status: TrafficLight = TrafficLight.OK
