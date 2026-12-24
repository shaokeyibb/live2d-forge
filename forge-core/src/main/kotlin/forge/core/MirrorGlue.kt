package forge.core

import org.umamo.render.eval.ParentSpaceMapping
import org.umamo.render.eval.parentSpaceAt
import org.umamo.runtime.model.Deformer
import org.umamo.runtime.model.DeformerId
import org.umamo.runtime.model.DrawableId
import org.umamo.runtime.model.Glue
import org.umamo.runtime.model.GluePair
import org.umamo.runtime.model.KeyformAxis
import org.umamo.runtime.model.KeyformCell
import org.umamo.runtime.model.KeyformGrid
import org.umamo.runtime.model.ParameterId
import org.umamo.runtime.model.PuppetModel
import org.umamo.runtime.model.RotationPivotForm
import org.umamo.runtime.model.WarpLatticeForm
import kotlin.math.abs
import kotlin.math.sqrt

/**
 * The coordinate of the rest cell: on every axis, the key nearest the parameter's default.
 *
 * @param PuppetModel      model The model.
 * @param List<KeyformAxis> axes The axes.
 * @return IntArray The coordinate.
 */
private fun restCoordinate(model: PuppetModel, axes: List<KeyformAxis>): IntArray =
	IntArray(axes.size) { axisIndex ->
		val axis = axes[axisIndex]
		val default = model.parameters.firstOrNull { it.id == axis.parameterId }?.default ?: 0f
		axis.keys.indices.minByOrNull { abs(axis.keys[it] - default) } ?: 0
	}

/**
 * How a source axis maps onto the mirrored target's axis.
 *
 * @property KeyformAxis axis    The target axis.
 * @property Boolean     flipped Whether key order reverses (the parameter's sign flips under the mirror).
 */
private class AxisMapping(val axis: KeyformAxis, val flipped: Boolean)

/**
 * The target axes for a mirror: parameters renamed through [parameterMap], keys negated (and their order
 * reversed) for parameters in [flip].
 */
private fun mirroredAxes(model: PuppetModel, axes: List<KeyformAxis>, parameterMap: Map<String, String>, flip: Set<String>): List<AxisMapping> =
	axes.map { axis ->
		val targetId = parameterMap[axis.parameterId.raw] ?: axis.parameterId.raw
		if (model.parameters.none { it.id.raw == targetId }) {
			throw RigError("mirror_keyforms: unknown parameter '$targetId'")
		}
		val flipped = axis.parameterId.raw in flip
		val keys = if (flipped) FloatArray(axis.keys.size) { index -> -axis.keys[axis.keys.size - 1 - index] } else axis.keys.copyOf()
		AxisMapping(KeyformAxis(ParameterId(targetId), keys), flipped)
	}

/**
 * A source cell coordinate mapped to the target grid.
 *
 * @param IntArray           coordinate The source coordinate.
 * @param List<AxisMapping>  mappings   The axis mappings.
 * @return IntArray The target coordinate.
 */
private fun mappedCoordinate(coordinate: IntArray, mappings: List<AxisMapping>): IntArray =
	IntArray(coordinate.size) { axisIndex ->
		if (mappings[axisIndex].flipped) mappings[axisIndex].axis.keys.size - 1 - coordinate[axisIndex] else coordinate[axisIndex]
	}

/**
 * World points mapped into a parent space (rest pose).
 *
 * @param ParentSpaceMapping space The parent space.
 * @param FloatArray         world Interleaved x, z.
 * @return FloatArray Local points.
 */
private fun toLocal(space: ParentSpaceMapping, world: FloatArray): FloatArray {
	val seed = if (space.isLattice) FloatArray(world.size) { 0.5f } else world

	return space.worldToLocalLinearized(world, seed, (0 until world.size / 2).toSet())
}

/**
 * Mirrors [source]'s keyforms onto [target] (left/right counterparts of the same kind).  For every key
 * combination, the source's displacement from its rest keyform is measured in world space, reflected
 * across the vertical axis (x negated), and applied to the target's rest keyform.  Warps must have the same
 * rows and columns; lattice columns pair with their mirror (column c ↔ columns − c).  Rotations mirror
 * their origin displacement and negate their angle change.  The target's grid is replaced.
 *
 * @param PuppetModel model        The model.
 * @param DeformerId  source       The authored deformer.
 * @param DeformerId  target       Its counterpart.
 * @param Map         parameterMap Parameter ids renamed for the target (e.g. ParamEyeLOpen → ParamEyeROpen).
 * @param Set         flip         Parameter ids whose sign flips under the mirror (e.g. ParamAngleX).
 * @return PuppetModel The model.
 */
internal fun mirrorKeyforms(model: PuppetModel, source: DeformerId, target: DeformerId, parameterMap: Map<String, String>, flip: Set<String>): PuppetModel {
	val sourceDeformer = model.deformerById[source] ?: throw RigError("mirror_keyforms: no deformer '${source.raw}'")
	val targetDeformer = model.deformerById[target] ?: throw RigError("mirror_keyforms: no deformer '${target.raw}'")
	val sourceSpace = parentSpaceAt(model, sourceDeformer.parent) ?: throw RigError("mirror_keyforms: source parent space does not resolve")
	val targetSpace = parentSpaceAt(model, targetDeformer.parent) ?: throw RigError("mirror_keyforms: target parent space does not resolve")

	return when {
		sourceDeformer is Deformer.Warp && targetDeformer is Deformer.Warp -> {
			if (sourceDeformer.rows != targetDeformer.rows || sourceDeformer.columns != targetDeformer.columns) {
				throw RigError("mirror_keyforms: lattices differ (${sourceDeformer.rows}x${sourceDeformer.columns} vs ${targetDeformer.rows}x${targetDeformer.columns})")
			}
			val grid = sourceDeformer.geometryGrid ?: throw RigError("mirror_keyforms: source has no keyforms")
			val targetGrid = targetDeformer.geometryGrid ?: throw RigError("mirror_keyforms: target has no keyforms")
			val sourceRest = sourceSpace.localToWorld(grid.cells.first { it.coordinate.contentEquals(restCoordinate(model, grid.axes)) }.form.controlPoints)
			val targetRestCell = targetGrid.cells.firstOrNull { it.coordinate.contentEquals(restCoordinate(model, targetGrid.axes)) } ?: targetGrid.cells.first()
			val targetRest = targetSpace.localToWorld(targetRestCell.form.controlPoints)
			val columns = sourceDeformer.columns + 1
			val mappings = mirroredAxes(model, grid.axes, parameterMap, flip)
			val cells =
				grid.cells.map { cell ->
					val world = sourceSpace.localToWorld(cell.form.controlPoints)
					val mirrored = FloatArray(world.size)

					for (point in 0 until world.size / 2) {
						val row = point / columns
						val column = point % columns
						val partner = row * columns + (columns - 1 - column)
						val dx = world[point * 2] - sourceRest[point * 2]
						val dz = world[point * 2 + 1] - sourceRest[point * 2 + 1]
						mirrored[partner * 2] = targetRest[partner * 2] - dx
						mirrored[partner * 2 + 1] = targetRest[partner * 2 + 1] + dz
					}

					KeyformCell(mappedCoordinate(cell.coordinate, mappings), WarpLatticeForm(toLocal(targetSpace, mirrored), cell.form.depth))
				}
			val replaced = targetDeformer.copy(geometryGrid = KeyformGrid(mappings.map { it.axis }, cells))
			model.copy(deformers = model.deformers.map { if (it.id == target) replaced else it })
		}

		sourceDeformer is Deformer.Rotation && targetDeformer is Deformer.Rotation -> {
			val grid = sourceDeformer.geometryGrid ?: throw RigError("mirror_keyforms: source has no keyforms")
			val targetGrid = targetDeformer.geometryGrid ?: throw RigError("mirror_keyforms: target has no keyforms")
			val sourceRestForm = grid.cells.first { it.coordinate.contentEquals(restCoordinate(model, grid.axes)) }.form
			val targetRestForm = (targetGrid.cells.firstOrNull { it.coordinate.contentEquals(restCoordinate(model, targetGrid.axes)) } ?: targetGrid.cells.first()).form
			val sourceRestOrigin = sourceSpace.localToWorld(floatArrayOf(sourceRestForm.originX, sourceRestForm.originY))
			val targetRestOrigin = targetSpace.localToWorld(floatArrayOf(targetRestForm.originX, targetRestForm.originY))
			val mappings = mirroredAxes(model, grid.axes, parameterMap, flip)
			val cells =
				grid.cells.map { cell ->
					val origin = sourceSpace.localToWorld(floatArrayOf(cell.form.originX, cell.form.originY))
					val mirroredWorld = floatArrayOf(targetRestOrigin[0] - (origin[0] - sourceRestOrigin[0]), targetRestOrigin[1] + (origin[1] - sourceRestOrigin[1]))
					val local = toLocal(targetSpace, mirroredWorld)
					val angle = targetRestForm.angle - (cell.form.angle - sourceRestForm.angle)
					val scale = targetRestForm.scale * (cell.form.scale / sourceRestForm.scale)
					KeyformCell(mappedCoordinate(cell.coordinate, mappings), RotationPivotForm(local[0], local[1], angle, scale))
				}
			val replaced = targetDeformer.copy(geometryGrid = KeyformGrid(mappings.map { it.axis }, cells))
			model.copy(deformers = model.deformers.map { if (it.id == target) replaced else it })
		}

		else -> throw RigError("mirror_keyforms: source and target must both be warps or both be rotations")
	}
}

/**
 * World rest positions of a drawable's vertices.
 *
 * @param PuppetModel model The model.
 * @param DrawableId  id    The drawable.
 * @return FloatArray Interleaved x, z.
 */
private fun restWorld(model: PuppetModel, id: DrawableId): FloatArray {
	val drawable = model.drawables.firstOrNull { it.id == id } ?: throw RigError("glue: no drawable '${id.raw}'")
	val mesh = drawable.mesh ?: throw RigError("glue: '${id.raw}' has no mesh")
	val space = parentSpaceAt(model, drawable.parentDeformerId) ?: throw RigError("glue: parent space of '${id.raw}' does not resolve")

	return space.localToWorld(mesh.localPositions)
}

/**
 * Glues two meshes so their shared vertices move together (Cubism's glue).  Pairs are given explicitly
 * ([pairs], vertex indices) or found at rest: every vertex of A within [tolerance] canvas pixels of a
 * vertex of B, nearest first, each vertex used once.  Each side moves toward the other by its weight.
 *
 * @return Pair The model and the number of welded pairs.
 */
internal fun glued(model: PuppetModel, meshA: DrawableId, meshB: DrawableId, pairs: List<Pair<Int, Int>>?, tolerance: Float, weightA: Float, weightB: Float, id: String?): Pair<PuppetModel, Int> {
	if (meshA == meshB) {
		throw RigError("glue: a mesh cannot be glued to itself")
	}

	val chosen =
		pairs ?: run {
			val a = restWorld(model, meshA)
			val b = restWorld(model, meshB)
			val candidates = ArrayList<Triple<Float, Int, Int>>()

			for (i in 0 until a.size / 2) {
				for (j in 0 until b.size / 2) {
					val dx = a[i * 2] - b[j * 2]
					val dz = a[i * 2 + 1] - b[j * 2 + 1]
					val distance = sqrt(dx * dx + dz * dz)

					if (distance <= tolerance) {
						candidates.add(Triple(distance, i, j))
					}
				}
			}

			val usedA = HashSet<Int>()
			val usedB = HashSet<Int>()
			candidates.sortedBy { it.first }.mapNotNull { (_, i, j) ->
				if (i !in usedA && j !in usedB) {
					usedA.add(i)
					usedB.add(j)
					i to j
				} else {
					null
				}
			}
		}

	if (chosen.isEmpty()) {
		throw RigError("glue: no vertex pairs within ${tolerance}px; move the meshes' seam vertices together or raise the tolerance")
	}

	val glue =
		Glue(
			meshA = meshA,
			meshB = meshB,
			pairs = chosen.map { (i, j) -> GluePair(i, j, weightA, weightB) },
			id = id ?: "Glue_${meshA.raw}_${meshB.raw}",
		)
	val others = model.glues.filterNot { (it.meshA == meshA && it.meshB == meshB) || (it.meshA == meshB && it.meshB == meshA) }

	return model.copy(glues = others + glue) to chosen.size
}
