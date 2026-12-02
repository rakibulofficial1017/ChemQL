// geometry — Areas, volumes, distances, and polygon helpers (angles in degrees). (ChemQL standard library)

[[[
def _g_positive(value, name):
    if value < 0:
        raise ValueError(name + " must not be negative.")
    return value

def _g_points(points, minimum=1):
    if not isinstance(points, (list, tuple)) or len(points) < minimum or any(len(p) != 2 for p in points):
        raise ValueError("points must be a list of at least " + str(minimum) + " [x, y] pairs.")
    return [(float(p[0]), float(p[1])) for p in points]

def _g_circle_area(radius):
    """Area of a circle."""
    import math
    return math.pi * _g_positive(radius, "radius") ** 2

def _g_circle_circumference(radius):
    """Circumference of a circle."""
    import math
    return 2 * math.pi * _g_positive(radius, "radius")

def _g_sphere_volume(radius):
    """Volume of a sphere."""
    import math
    return 4 / 3 * math.pi * _g_positive(radius, "radius") ** 3

def _g_sphere_area(radius):
    """Surface area of a sphere."""
    import math
    return 4 * math.pi * _g_positive(radius, "radius") ** 2

def _g_cylinder_volume(radius, height):
    """Volume of a cylinder."""
    import math
    return math.pi * _g_positive(radius, "radius") ** 2 * _g_positive(height, "height")

def _g_cylinder_area(radius, height):
    """Total surface area of a cylinder."""
    import math
    return 2 * math.pi * _g_positive(radius, "radius") * (radius + _g_positive(height, "height"))

def _g_cone_volume(radius, height):
    """Volume of a cone."""
    import math
    return math.pi * _g_positive(radius, "radius") ** 2 * _g_positive(height, "height") / 3

def _g_triangle_area(base, height):
    """Area of a triangle from base and height."""
    return 0.5 * _g_positive(base, "base") * _g_positive(height, "height")

def _g_triangle_area_sides(a, b, c):
    """Area of a triangle from its three side lengths (Heron's formula)."""
    if min(a, b, c) <= 0 or a + b <= c or a + c <= b or b + c <= a:
        raise ValueError("Sides do not form a triangle.")
    s = (a + b + c) / 2
    return (s * (s - a) * (s - b) * (s - c)) ** 0.5

def _g_triangle_angles(a, b, c):
    """The three angles (degrees) opposite sides a, b, c."""
    import math
    _g_triangle_area_sides(a, b, c)
    angle_a = math.degrees(math.acos((b * b + c * c - a * a) / (2 * b * c)))
    angle_b = math.degrees(math.acos((a * a + c * c - b * b) / (2 * a * c)))
    return [angle_a, angle_b, 180.0 - angle_a - angle_b]

def _g_regular_polygon_area(sides, length):
    """Area of a regular polygon with the given number of sides and side length."""
    import math
    if int(sides) != sides or sides < 3:
        raise ValueError("sides must be an integer of at least 3.")
    return sides * _g_positive(length, "length") ** 2 / (4 * math.tan(math.pi / sides))

def _g_distance(p, q):
    """Distance between two points of any equal dimension."""
    if len(p) != len(q):
        raise ValueError("points must have the same dimension.")
    return sum((a - b) ** 2 for a, b in zip(p, q)) ** 0.5

def _g_midpoint(p, q):
    """Midpoint between two points."""
    if len(p) != len(q):
        raise ValueError("points must have the same dimension.")
    return [(a + b) / 2 for a, b in zip(p, q)]

def _g_slope(p, q):
    """Slope of the line through two [x, y] points."""
    if q[0] == p[0]:
        raise ValueError("Vertical line has no slope.")
    return (q[1] - p[1]) / (q[0] - p[0])

def _g_rotate_point(point, degrees_angle, center=None):
    """Rotate an [x, y] point counter-clockwise about a centre (default origin)."""
    import math
    cx, cy = (0.0, 0.0) if center is None else center
    angle = math.radians(degrees_angle)
    dx, dy = point[0] - cx, point[1] - cy
    return [cx + dx * math.cos(angle) - dy * math.sin(angle), cy + dx * math.sin(angle) + dy * math.cos(angle)]

def _g_polygon_area(points):
    """Area of a polygon from its vertices (shoelace formula)."""
    pts = _g_points(points, 3)
    total = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))
    return abs(total) / 2

def _g_polygon_perimeter(points):
    """Perimeter of a polygon from its vertices."""
    pts = _g_points(points, 3)
    return sum(_g_distance(p, q) for p, q in zip(pts, pts[1:] + pts[:1]))

def _g_centroid(points):
    """Average position of a set of [x, y] points."""
    pts = _g_points(points)
    return [sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)]

def _g_bounding_box(points):
    """[min_x, min_y, max_x, max_y] around a set of points."""
    pts = _g_points(points)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]

def _g_point_in_polygon(point, polygon):
    """True if a point lies inside a polygon (ray casting)."""
    pts = _g_points(polygon, 3)
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside

def _g_convex_hull(points):
    """Vertices of the convex hull in counter-clockwise order."""
    pts = sorted(set(_g_points(points)))
    if len(pts) < 3:
        return [list(p) for p in pts]

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return [list(p) for p in lower[:-1] + upper[:-1]]

def _g_line_intersection(p1, p2, p3, p4):
    """Intersection of line p1-p2 with line p3-p4, or None if parallel."""
    x1, y1, x2, y2 = p1[0], p1[1], p2[0], p2[1]
    x3, y3, x4, y4 = p3[0], p3[1], p4[0], p4[1]
    denominator = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denominator) < 1e-12:
        return None
    a = x1 * y2 - y1 * x2
    b = x3 * y4 - y3 * x4
    return [(a * (x3 - x4) - (x1 - x2) * b) / denominator, (a * (y3 - y4) - (y1 - y2) * b) / denominator]
]]]

public func circle_area{radius}
    return _g_circle_area(radius)
endfunc

public func circle_circumference{radius}
    return _g_circle_circumference(radius)
endfunc

public func sphere_volume{radius}
    return _g_sphere_volume(radius)
endfunc

public func sphere_area{radius}
    return _g_sphere_area(radius)
endfunc

public func cylinder_volume{radius, height}
    return _g_cylinder_volume(radius, height)
endfunc

public func cylinder_area{radius, height}
    return _g_cylinder_area(radius, height)
endfunc

public func cone_volume{radius, height}
    return _g_cone_volume(radius, height)
endfunc

public func triangle_area{base, height}
    return _g_triangle_area(base, height)
endfunc

public func triangle_area_sides{a, b, c}
    return _g_triangle_area_sides(a, b, c)
endfunc

public func triangle_angles{a, b, c}
    return _g_triangle_angles(a, b, c)
endfunc

public func regular_polygon_area{sides, length}
    return _g_regular_polygon_area(sides, length)
endfunc

public func distance{p, q}
    return _g_distance(p, q)
endfunc

public func midpoint{p, q}
    return _g_midpoint(p, q)
endfunc

public func slope{p, q}
    return _g_slope(p, q)
endfunc

public func rotate_point{point, degrees_angle, center?}
    return _g_rotate_point(point, degrees_angle, center)
endfunc

public func polygon_area{points}
    return _g_polygon_area(points)
endfunc

public func polygon_perimeter{points}
    return _g_polygon_perimeter(points)
endfunc

public func centroid{points}
    return _g_centroid(points)
endfunc

public func bounding_box{points}
    return _g_bounding_box(points)
endfunc

public func point_in_polygon{point, polygon}
    return _g_point_in_polygon(point, polygon)
endfunc

public func convex_hull{points}
    return _g_convex_hull(points)
endfunc

public func line_intersection{p1, p2, p3, p4}
    return _g_line_intersection(p1, p2, p3, p4)
endfunc
