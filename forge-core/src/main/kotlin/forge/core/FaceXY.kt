package forge.core

import org.umamo.render.eval.parentSpaceAt
import org.umamo.runtime.model.Deformer
import org.umamo.runtime.model.DeformerId
import org.umamo.runtime.model.KeyformAxis
import org.umamo.runtime.model.KeyformCell
import org.umamo.runtime.model.KeyformGrid
import org.umamo.runtime.model.ParameterId
import org.umamo.runtime.model.PuppetModel
import org.umamo.runtime.model.WarpLatticeForm
import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.sin

/**
 * Face XY auto generation (a starting point, as in the Cubism Editor): the warp's rest lattice is treated
 * as lying on an ellipsoid whose radii are its half extents times [depth]; turning the head by θ rotates
 * each control point about the vertical (AngleX) and horizontal (AngleY) axes and projects it back, so
 * the far side compresses and the near side widens.  Writes the full grid over the two parameters' min /
 * default / max keys (9 keyforms, corners included), replacing the warp's keyforms.
 *
 * @param PuppetModel model      The model.
 * @param DeformerId  warpId     The face XY warp.
 * @param Float       maxAngle   The effective turn in degrees at each parameter's extreme.
 * @param Float       depth      Radius factor (> 1 flattens the curvature).
 * @param String      parameterX The horizontal turn parameter.
 * @param String      parameterY The vertical turn parameter.
 * @return PuppetModel The model.
 */
internal fun faceXY(model: PuppetModel, warpId: DeformerId, maxAngle: Float, depth: Float, parameterX: String, parameterY: String): PuppetModel {
	val warp = model.deformerById[warpId] as? Deformer.Warp ?: throw RigError("face_xy: '${warpId.raw}' is not a warp")
	val grid = warp.geometryGrid ?: throw RigError("face_xy: the warp has no keyforms")
	val px = model.parameters.firstOrNull { it.id.raw == parameterX } ?: throw RigError("face_xy: unknown parameter $parameterX")
	val py = model.parameters.firstOrNull { it.id.raw == parameterY } ?: throw RigError("face_xy: unknown parameter $parameterY")

	if (grid.axes.any { it.parameterId != px.id && it.parameterId != py.id }) {
		throw RigError("face_xy: the warp keys other parameters; give face XY its own warp")
	}

	val restCell =
		grid.cells.firstOrNull { cell ->
			cell.coordinate.withIndex().all { (axisIndex, key) ->
				val axis = grid.axes[axisIndex]
				val default = if (axis.parameterId == px.id) px.default else py.default
				abs(axis.keys[key] - default) < 1e-4f
			}
		} ?: grid.cells.first()
	val space = parentSpaceAt(model, warp.parent) ?: throw RigError("face_xy: parent space does not resolve")
	val rest = space.localToWorld(restCell.form.controlPoints)
	var minX = Float.POSITIVE_INFINITY
	var maxX = Float.NEGATIVE_INFINITY
	var minZ = Float.POSITIVE_INFINITY
	var maxZ = Float.NEGATIVE_INFINITY

	for (index in 0 until rest.size / 2) {
		minX = minOf(minX, rest[index * 2])
		maxX = maxOf(maxX, rest[index * 2])
		minZ = minOf(minZ, rest[index * 2 + 1])
		maxZ = maxOf(maxZ, rest[index * 2 + 1])
	}

	val cx = (minX + maxX) / 2f
	val cz = (minZ + maxZ) / 2f
	val rx = (maxX - minX) / 2f * depth
	val rz = (maxZ - minZ) / 2f * depth
	val keysX = floatArrayOf(px.min, px.default, px.max).distinct().sorted().toFloatArray()
	val keysY = floatArrayOf(py.min, py.default, py.max).distinct().sorted().toFloatArray()
	val spanX = maxOf(abs(px.min - px.default), abs(px.max - px.default)).takeIf { it > 0f } ?: 1f
	val spanY = maxOf(abs(py.min - py.default), abs(py.max - py.default)).takeIf { it > 0f } ?: 1f
	val radians = Math.toRadians(maxAngle.toDouble()).toFloat()
	val cells = ArrayList<KeyformCell<WarpLatticeForm>>()

	for ((yIndex, keyY) in keysY.withIndex()) {
		for ((xIndex, keyX) in keysX.withIndex()) {
			val thetaX = radians * (keyX - px.default) / spanX
			// Cubism convention (measured on the official samples): AngleX + moves the face toward canvas +x,
			// AngleY + moves it up the canvas.
			val thetaY = radians * (keyY - py.default) / spanY
			val turned = FloatArray(rest.size)

			for (index in 0 until rest.size / 2) {
				val u = ((rest[index * 2] - cx) / rx).coerceIn(-0.999f, 0.999f)
				val v = ((rest[index * 2 + 1] - cz) / rz).coerceIn(-0.999f, 0.999f)
				turned[index * 2] = cx + rx * sin(asin(u) + thetaX)
				turned[index * 2 + 1] = cz + rz * sin(asin(v) + thetaY)
			}

			val seed = if (space.isLattice) FloatArray(turned.size) { 0.5f } else turned
			val local = space.worldToLocalLinearized(turned, seed, (0 until turned.size / 2).toSet())
			cells.add(KeyformCell(intArrayOf(xIndex, yIndex), WarpLatticeForm(local, restCell.form.depth)))
		}
	}

	val replaced = warp.copy(geometryGrid = KeyformGrid(listOf(KeyformAxis(ParameterId(parameterX), keysX), KeyformAxis(ParameterId(parameterY), keysY)), cells))

	return model.copy(deformers = model.deformers.map { if (it.id == warpId) replaced else it })
}
