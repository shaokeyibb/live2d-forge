package forge.core

import org.umamo.render.RehomedChildren
import org.umamo.render.childrenRehomed
import org.umamo.render.eval.canvasToWorld
import org.umamo.render.eval.parentSpaceAt
import org.umamo.runtime.model.Deformer
import org.umamo.runtime.model.DeformerId
import org.umamo.runtime.model.Drawable
import org.umamo.runtime.model.DrawableId
import org.umamo.runtime.model.DrawableMesh
import org.umamo.runtime.model.Glue
import org.umamo.runtime.model.GluePair
import org.umamo.runtime.model.KeyformCell
import org.umamo.runtime.model.KeyformGrid
import org.umamo.runtime.model.MeshDeltaForm
import org.umamo.runtime.model.OrgChild
import org.umamo.runtime.model.PuppetModel
import org.umamo.runtime.model.RotationPivotForm
import kotlin.math.sqrt

/** What skinning created. */
internal class SkinResult(val model: PuppetModel, val segments: List<DrawableId>, val rotations: List<DeformerId>)

/**
 * Squared distance from a point to a segment, and the segment parameter of the nearest point.
 */
private fun distanceToSegment(px: Float, pz: Float, ax: Float, az: Float, bx: Float, bz: Float): Float {
	val dx = bx - ax
	val dz = bz - az
	val lengthSquared = dx * dx + dz * dz
	val t = if (lengthSquared == 0f) 0f else (((px - ax) * dx + (pz - az) * dz) / lengthSquared).coerceIn(0f, 1f)
	val cx = ax + dx * t - px
	val cz = az + dz * t - pz

	return cx * cx + cz * cz
}

/**
 * Cubism-style skinning of one drawable: the mesh is cut into one segment per bone of the joint chain
 * (each triangle goes to the bone nearest its centroid at rest), a chain of nested rotation deformers is
 * built with a pivot at every joint but the tip, each segment hangs under its bone's rotation, and
 * consecutive segments are glued along the vertices they share.  Nothing moves at rest.  The segments
 * share the original's texture binding (UVs are copied, pixels untouched) and replace it in the part
 * tree and in every mask list.
 *
 * @param PuppetModel        model     The model.
 * @param DrawableId         id        The drawable to skin.
 * @param List<FloatArray>   joints    Joint positions in canvas px, root first, at least two.
 * @param String             prefix    Id prefix for the created segments and rotations.
 * @return SkinResult The model, the segments and the rotations (root first).
 */
internal fun skinned(model: PuppetModel, id: DrawableId, joints: List<FloatArray>, prefix: String): SkinResult {
	if (joints.size < 2) {
		throw RigError("skin: give at least two joints (root and tip)")
	}

	val original = model.drawables.firstOrNull { it.id == id } ?: throw RigError("skin: no drawable '${id.raw}'")
	val mesh = original.mesh ?: throw RigError("skin: '${id.raw}' has no mesh")
	val parentSpace = parentSpaceAt(model, original.parentDeformerId) ?: throw RigError("skin: parent space does not resolve")
	val world = parentSpace.localToWorld(mesh.localPositions)
	val jointsWorld = joints.map { canvasToWorld(it) }
	val bones = jointsWorld.size - 1
	val triangleBone = IntArray(mesh.triangleCount)

	for (triangle in 0 until mesh.triangleCount) {
		var cx = 0f
		var cz = 0f

		for (corner in 0 until 3) {
			val vertex = mesh.indices[triangle * 3 + corner]
			cx += world[vertex * 2] / 3f
			cz += world[vertex * 2 + 1] / 3f
		}

		triangleBone[triangle] = (0 until bones).minBy { bone ->
			distanceToSegment(cx, cz, jointsWorld[bone][0], jointsWorld[bone][1], jointsWorld[bone + 1][0], jointsWorld[bone + 1][1])
		}
	}

	// Rotation chain: one pivot per bone, at the bone's root joint, each nested in the previous.
	var working = model
	val rotations = ArrayList<DeformerId>()
	var parent = original.parentDeformerId

	for (bone in 0 until bones) {
		val space = parentSpaceAt(working, parent) ?: throw RigError("skin: rotation parent space does not resolve")
		val seed = if (space.isLattice) floatArrayOf(0.5f, 0.5f) else jointsWorld[bone]
		val origin = space.worldToLocalLinearized(jointsWorld[bone], seed, setOf(0))
		val rotationId = DeformerId("${prefix}_Rot$bone").let { candidate -> if (working.deformerById.containsKey(candidate)) throw RigError("skin: '${candidate.raw}' already exists") else candidate }
		val rotation =
			Deformer.Rotation(
				id = rotationId,
				name = "${original.name} rot $bone",
				parent = parent,
				partId = working.parts.firstOrNull { part -> part.children.any { it is OrgChild.Drawable && it.id == id } }?.id,
				baseAngle = 0f,
				geometryGrid = KeyformGrid(emptyList(), listOf(KeyformCell(IntArray(0), RotationPivotForm(origin[0], origin[1], 0f, 1f)))),
			)
		working = working.copy(deformers = working.deformers + rotation)
		rotations.add(rotationId)
		parent = rotationId
	}

	// Segments: the original's vertices that each bone's triangles use, re-indexed.
	val segments = ArrayList<Drawable>()
	val vertexMaps = ArrayList<Map<Int, Int>>()

	for (bone in 0 until bones) {
		val triangles = (0 until mesh.triangleCount).filter { triangleBone[it] == bone }

		if (triangles.isEmpty()) {
			continue
		}

		val used = triangles.flatMap { triangle -> (0 until 3).map { mesh.indices[triangle * 3 + it] } }.distinct().sorted()
		val remap = used.withIndex().associate { (newIndex, oldIndex) -> oldIndex to newIndex }
		fun pick(source: FloatArray) = FloatArray(used.size * 2) { index -> source[used[index / 2] * 2 + index % 2] }
		val segmentMesh =
			DrawableMesh(
				positions = pick(mesh.positions),
				localPositions = pick(mesh.localPositions),
				uvs = pick(mesh.uvs),
				indices = IntArray(triangles.size * 3) { index -> remap.getValue(mesh.indices[triangles[index / 3] * 3 + index % 3]) },
			)
		val grid =
			original.geometryGrid?.let { geometry ->
				KeyformGrid(geometry.axes, geometry.cells.map { cell -> KeyformCell(cell.coordinate, MeshDeltaForm(pick(cell.form.positionDeltas))) })
			}
		segments.add(original.copy(id = DrawableId("${prefix}_Seg$bone"), name = "${original.name} $bone", mesh = segmentMesh, geometryGrid = grid))
		vertexMaps.add(remap)
	}

	val segmentIds = segments.map { it.id }
	val replaceInList = { ids: List<DrawableId> -> ids.flatMap { if (it == id) segmentIds else listOf(it) } }
	val withSegments =
		working.copy(
			drawables = working.drawables.flatMap { drawable -> if (drawable.id == id) segments else listOf(drawable.copy(maskedBy = replaceInList(drawable.maskedBy))) },
			parts =
				working.parts.map { part ->
					part.copy(children = part.children.flatMap { child -> if (child is OrgChild.Drawable && child.id == id) segmentIds.map { OrgChild.Drawable(it) } else listOf(child) })
				},
			rootChildren = working.rootChildren.flatMap { child -> if (child is OrgChild.Drawable && child.id == id) segmentIds.map { OrgChild.Drawable(it) } else listOf(child) },
			glues = working.glues.filterNot { it.meshA == id || it.meshB == id },
		)

	// Hang every segment under its bone's rotation without moving it.
	var rehomed = withSegments

	for ((index, segment) in segments.withIndex()) {
		val bone = segment.id.raw.substringAfterLast("_Seg").toInt()
		val moved = rehomed.copy(drawables = rehomed.drawables.map { if (it.id == segment.id) it.copy(parentDeformerId = rotations[bone]) else it })
		val result = childrenRehomed(rehomed, moved, RehomedChildren(listOf(segment.id), emptyList()))

		if (result.unconvertedDrawables.isNotEmpty()) {
			throw RigError("skin: could not keep segment $index in place")
		}

		rehomed = result.model
	}

	// Glue consecutive segments along the vertices they share.
	val glues = ArrayList<Glue>()

	for (index in 0 until segments.size - 1) {
		val shared = vertexMaps[index].keys.intersect(vertexMaps[index + 1].keys).sorted()

		if (shared.isNotEmpty()) {
			glues.add(
				Glue(
					meshA = segments[index].id,
					meshB = segments[index + 1].id,
					pairs = shared.map { vertex -> GluePair(vertexMaps[index].getValue(vertex), vertexMaps[index + 1].getValue(vertex), 0.5f, 0.5f) },
					id = "Glue_${segments[index].id.raw}_${segments[index + 1].id.raw}",
				),
			)
		}
	}

	return SkinResult(rehomed.copy(glues = rehomed.glues + glues), segmentIds, rotations)
}

/**
 * Joints for skinning from a root point and a segment count: the tip is the mesh vertex farthest from
 * the root at rest, and the joints are spaced evenly on the straight line between them.
 *
 * @param PuppetModel model    The model.
 * @param DrawableId  id       The drawable.
 * @param FloatArray  root     The root in canvas px.
 * @param Int         segments The number of bones.
 * @return List<FloatArray> The joints in canvas px.
 */
internal fun straightJoints(model: PuppetModel, id: DrawableId, root: FloatArray, segments: Int): List<FloatArray> {
	val drawable = model.drawables.firstOrNull { it.id == id } ?: throw RigError("skin: no drawable '${id.raw}'")
	val mesh = drawable.mesh ?: throw RigError("skin: '${id.raw}' has no mesh")
	val world = parentSpaceAt(model, drawable.parentDeformerId)?.localToWorld(mesh.localPositions) ?: throw RigError("skin: parent space does not resolve")
	val rootWorld = canvasToWorld(root)
	var tip = 0
	var best = -1f

	for (vertex in 0 until world.size / 2) {
		val dx = world[vertex * 2] - rootWorld[0]
		val dz = world[vertex * 2 + 1] - rootWorld[1]
		val distance = sqrt(dx * dx + dz * dz)

		if (distance > best) {
			best = distance
			tip = vertex
		}
	}

	val tipCanvas = floatArrayOf(world[tip * 2], -world[tip * 2 + 1])

	return (0..segments).map { step ->
		val t = step.toFloat() / segments
		floatArrayOf(root[0] + (tipCanvas[0] - root[0]) * t, root[1] + (tipCanvas[1] - root[1]) * t)
	}
}
