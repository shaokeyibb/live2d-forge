package forge.core

import java.io.File
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.float
import kotlinx.serialization.json.floatOrNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.umamo.edit.keyform.withGeometryKeyInserted
import org.umamo.edit.keyform.withGeometryKeyRemoved
import org.umamo.edit.structure.freshDeformerId
import org.umamo.edit.structure.freshDeformerName
import org.umamo.format.uma.Uma
import org.umamo.format.uma.UmaModel
import org.umamo.format.uma.textures.UmaPixelSource
import org.umamo.format.uma.textures.UmaRenderPagePixels
import org.umamo.interop.uma.UmaDocumentBridge
import org.umamo.render.RehomedChildren
import org.umamo.render.childrenRehomed
import org.umamo.render.eval.ParentSpaceMapping
import org.umamo.render.eval.canvasToWorld
import org.umamo.render.eval.parentSpaceAt
import org.umamo.render.eval.warpLatticeAt
import org.umamo.runtime.model.Deformer
import org.umamo.runtime.model.DeformerId
import org.umamo.runtime.model.DrawableId
import org.umamo.runtime.model.KeyformCell
import org.umamo.runtime.model.KeyformGrid
import org.umamo.runtime.model.KeyformOwner
import org.umamo.runtime.model.MeshDeltaForm
import org.umamo.runtime.model.Parameter
import org.umamo.runtime.keyform.withAxisSeeded
import org.umamo.runtime.model.PartId
import org.umamo.runtime.model.PuppetModel
import org.umamo.runtime.model.RotationPivotForm
import org.umamo.runtime.model.WarpLatticeForm
import org.umamo.runtime.model.deformerChain
import org.umamo.runtime.model.partByDrawable

/** A failed rig operation; the message names the operation and why. */
class RigError(message: String) : Exception(message)

/** The UMA document a project holds and the model it describes. */
internal class LoadedPuppet(val document: UmaModel, val model: PuppetModel)

/**
 * Reads the project's puppet.
 *
 * @param ForgeProject project The project.
 * @return LoadedPuppet The document and its model.
 */
internal fun loadPuppet(project: ForgeProject): LoadedPuppet {
	val document = Uma.read(project.packPuppet())

	return LoadedPuppet(document, UmaDocumentBridge.modelOf(document))
}

/**
 * Saves [model] over the document it was read from, so textures, tiles and every entry this writer
 * does not own carry through unchanged.
 *
 * @param ForgeProject project The project.
 * @param LoadedPuppet loaded  What was read.
 * @param PuppetModel  model   The edited model.
 */
internal fun savePuppet(project: ForgeProject, loaded: LoadedPuppet, model: PuppetModel) {
	val stored = loaded.document.textures?.renderPages != null
	val pixels = UmaPixelSource({ null }, if (stored) UmaRenderPagePixels.Retained else UmaRenderPagePixels.Derived, null)
	project.unpackPuppet(Uma.write(UmaDocumentBridge.documentOf(loaded.document, model, pixels)))
}

/** One thing a rig operation can address. */
private sealed interface RigTarget {
	data class Drawable(val id: DrawableId) : RigTarget

	data class Deformer(val id: DeformerId) : RigTarget

	data class Part(val id: PartId) : RigTarget
}

/**
 * Resolves an id or a display name to a drawable, deformer or part.
 *
 * @param PuppetModel model The model.
 * @param String      key   An id or a unique name.
 * @return RigTarget The target.
 */
private fun resolve(model: PuppetModel, key: String): RigTarget {
	model.drawables.firstOrNull { it.id.raw == key }?.let { return RigTarget.Drawable(it.id) }
	model.deformers.firstOrNull { it.id.raw == key }?.let { return RigTarget.Deformer(it.id) }
	model.parts.firstOrNull { it.id.raw == key }?.let { return RigTarget.Part(it.id) }
	val byName =
		model.drawables.filter { it.name == key }.map { RigTarget.Drawable(it.id) } +
			model.deformers.filter { it.name == key }.map { RigTarget.Deformer(it.id) } +
			model.parts.filter { it.name == key }.map { RigTarget.Part(it.id) }

	return when (byName.size) {
		1 -> byName.single()
		0 -> throw RigError("no drawable, deformer or part with id or name '$key'")
		else -> throw RigError("name '$key' is ambiguous; use the id")
	}
}

/**
 * The drawables a part carries, recursively.
 *
 * @param PuppetModel model The model.
 * @param PartId      id    The part.
 * @return List<DrawableId> The drawables.
 */
private fun drawablesUnder(model: PuppetModel, id: PartId): List<DrawableId> {
	val byPart = model.partByDrawable()
	val subtree = HashSet<PartId>()
	val stack = ArrayDeque(listOf(id))

	while (stack.isNotEmpty()) {
		val part = stack.removeLast()

		if (subtree.add(part)) {
			model.parts.firstOrNull { it.id == part }?.children?.forEach { child ->
				if (child is org.umamo.runtime.model.OrgChild.Part) {
					stack.addLast(child.id)
				}
			}
		}
	}

	return model.drawables.filter { byPart[it.id] in subtree }.map { it.id }
}

/**
 * The outermost drawables and deformers of [targets]: parts expand to their drawables, and anything
 * a selected deformer already carries is dropped (it follows its ancestor).
 *
 * @param PuppetModel     model   The model.
 * @param List<RigTarget> targets The targets.
 * @return Pair The drawables and deformers.
 */
private fun outermost(model: PuppetModel, targets: List<RigTarget>): Pair<List<DrawableId>, List<DeformerId>> {
	val selectedDeformers = targets.filterIsInstance<RigTarget.Deformer>().map { it.id }.toSet()
	val selectedDrawables =
		targets.flatMap { target ->
			when (target) {
				is RigTarget.Drawable -> listOf(target.id)
				is RigTarget.Part -> drawablesUnder(model, target.id)
				is RigTarget.Deformer -> emptyList()
			}
		}.toSet()
	val carried = { parent: DeformerId? -> parent != null && model.deformerChain(parent).any { it.id in selectedDeformers } }
	val drawables = model.drawables.filter { it.id in selectedDrawables && it.mesh != null && !carried(it.parentDeformerId) }.map { it.id }
	val deformers = model.deformers.filter { it.id in selectedDeformers && !carried(it.parent) }.map { it.id }

	return drawables to deformers
}

/**
 * The deepest deformer every one of [parents] sits under, or null for the root.
 *
 * @param PuppetModel       model   The model.
 * @param List<DeformerId?> parents The parents.
 * @return DeformerId? The common ancestor.
 */
private fun commonAncestor(model: PuppetModel, parents: List<DeformerId?>): DeformerId? {
	val chains = parents.map { parent -> parent?.let { id -> model.deformerChain(id).map { it.id }.reversed() }.orEmpty() }
	val shortest = chains.minOfOrNull { it.size } ?: 0
	var shared: DeformerId? = null

	for (depth in 0 until shortest) {
		val candidate = chains.first()[depth]

		if (chains.any { it[depth] != candidate }) {
			break
		}

		shared = candidate
	}

	return shared
}

/**
 * World points (x, z) at rest of everything the given items carry.
 *
 * @param PuppetModel      model     The model.
 * @param List<DrawableId> drawables The drawables.
 * @param List<DeformerId> deformers The deformers.
 * @return FloatArray Interleaved x, z.
 */
private fun carriedWorldPoints(model: PuppetModel, drawables: List<DrawableId>, deformers: List<DeformerId>): FloatArray {
	val underDeformers =
		model.drawables.filter { drawable ->
			drawable.mesh != null && drawable.parentDeformerId?.let { parent -> model.deformerChain(parent).any { it.id in deformers } } == true
		}.map { it.id }
	val points = ArrayList<FloatArray>()

	for (id in (drawables + underDeformers).distinct()) {
		val drawable = model.drawables.first { it.id == id }
		val mesh = drawable.mesh ?: continue
		val space = parentSpaceAt(model, drawable.parentDeformerId) ?: continue
		points.add(space.localToWorld(mesh.localPositions))
	}

	for (id in deformers) {
		if (model.deformerById[id] is Deformer.Warp) {
			warpLatticeAt(model, emptyMap(), id)?.world?.let(points::add)
		}
	}

	return points.fold(FloatArray(0)) { all, next -> all + next }
}

/**
 * Bounds of interleaved x, z points: minX, maxX, minZ, maxZ.
 *
 * @param FloatArray world The points.
 * @return FloatArray The bounds.
 */
private fun boundsOf(world: FloatArray): FloatArray {
	var minX = Float.POSITIVE_INFINITY
	var maxX = Float.NEGATIVE_INFINITY
	var minZ = Float.POSITIVE_INFINITY
	var maxZ = Float.NEGATIVE_INFINITY

	for (index in 0 until world.size / 2) {
		minX = minOf(minX, world[index * 2])
		maxX = maxOf(maxX, world[index * 2])
		minZ = minOf(minZ, world[index * 2 + 1])
		maxZ = maxOf(maxZ, world[index * 2 + 1])
	}

	return floatArrayOf(minX, maxX, minZ, maxZ)
}

/**
 * World points mapped into a parent space.
 *
 * @param ParentSpaceMapping space The parent space at rest.
 * @param FloatArray         world Interleaved x, z.
 * @return FloatArray The points in the parent's coordinates.
 */
private fun intoParent(space: ParentSpaceMapping, world: FloatArray): FloatArray {
	val seed = if (space.isLattice) FloatArray(world.size) { 0.5f } else world

	return space.worldToLocalLinearized(world, seed, (0 until world.size / 2).toSet())
}

/**
 * Re-parents [drawables] and [deformers] under [newParent] without moving anything at rest.
 *
 * @param PuppetModel      before    The model before the move.
 * @param PuppetModel      withNew   The model already holding [newParent] (if new).
 * @param DeformerId?      newParent The new parent.
 * @param List<DrawableId> drawables The drawables to move.
 * @param List<DeformerId> deformers The deformers to move.
 * @return PuppetModel The rehomed model.
 */
private fun rehome(before: PuppetModel, withNew: PuppetModel, newParent: DeformerId?, drawables: List<DrawableId>, deformers: List<DeformerId>): PuppetModel {
	val reparented =
		withNew.copy(
			drawables = withNew.drawables.map { if (it.id in drawables) it.copy(parentDeformerId = newParent) else it },
			deformers =
				withNew.deformers.map { deformer ->
					when {
						deformer.id !in deformers -> deformer
						deformer is Deformer.Warp -> deformer.copy(parent = newParent)
						deformer is Deformer.Rotation -> deformer.copy(parent = newParent)
						else -> deformer
					}
				},
		)
	val result = childrenRehomed(before, reparented, RehomedChildren(drawables, deformers))

	if (result.unconvertedDrawables.isNotEmpty() || result.unconvertedDeformers.isNotEmpty()) {
		throw RigError("could not keep in place: ${result.unconvertedDrawables.map { it.raw } + result.unconvertedDeformers.map { it.raw }}")
	}

	return result.model
}

/**
 * A fresh deformer id: [requested] when free, else a numbered variant of it or of [base].
 *
 * @param PuppetModel model     The model.
 * @param String?     requested The id the caller asked for.
 * @param String      base      The fallback base.
 * @return DeformerId The id.
 */
private fun deformerIdFor(model: PuppetModel, requested: String?, base: String): DeformerId =
	if (requested != null && model.deformers.none { it.id.raw == requested } && model.drawables.none { it.id.raw == requested }) DeformerId(requested) else model.freshDeformerId(requested ?: base)

/**
 * Creates a warp around [targets], born with one keyform: their rest bounds grown by [marginPercent]
 * of the larger side, as a rows x columns lattice.  The targets move under it without moving.
 *
 * @return Pair The model and the new warp's id.
 */
private fun createWarp(model: PuppetModel, targets: List<RigTarget>, rows: Int, columns: Int, marginPercent: Float, id: String?, name: String?): Pair<PuppetModel, DeformerId> {
	val (drawables, deformers) = outermost(model, targets)

	if (drawables.isEmpty() && deformers.isEmpty()) {
		throw RigError("create_warp: nothing to wrap")
	}

	val parent = commonAncestor(model, drawables.map { d -> model.drawables.first { it.id == d }.parentDeformerId } + deformers.map { model.deformerById.getValue(it).parent })
	val world = carriedWorldPoints(model, drawables, deformers)
	val bounds = boundsOf(world)
	val larger = maxOf(bounds[1] - bounds[0], bounds[3] - bounds[2]).takeIf { it > 0f } ?: 1f
	val margin = larger * marginPercent / 100f
	val left = bounds[0] - margin
	val top = bounds[3] + margin
	val width = bounds[1] - bounds[0] + margin * 2
	val height = bounds[3] - bounds[2] + margin * 2
	val lattice = FloatArray((rows + 1) * (columns + 1) * 2)

	for (row in 0..rows) {
		for (column in 0..columns) {
			val index = row * (columns + 1) + column
			lattice[index * 2] = left + width * column / columns
			lattice[index * 2 + 1] = top - height * row / rows
		}
	}

	val space = parentSpaceAt(model, parent) ?: throw RigError("create_warp: the parent space does not resolve")
	val warpId = deformerIdFor(model, id, "Warp")
	val part = drawables.firstOrNull()?.let { model.partByDrawable()[it] } ?: deformers.firstOrNull()?.let { model.deformerById[it]?.partId }
	val warp =
		Deformer.Warp(
			id = warpId,
			name = name ?: id ?: model.freshDeformerName("Warp"),
			parent = parent,
			partId = part,
			rows = rows,
			columns = columns,
			isQuadTransform = false,
			geometryGrid = KeyformGrid(emptyList(), listOf(KeyformCell(IntArray(0), WarpLatticeForm(intoParent(space, lattice))))),
		)
	val insertAt = model.deformers.indexOfFirst { it.id in deformers }.takeIf { it >= 0 } ?: model.deformers.size
	val withWarp = model.copy(deformers = model.deformers.toMutableList().apply { add(insertAt, warp) })

	return rehome(model, withWarp, warpId, drawables, deformers) to warpId
}

/**
 * Creates a rotation deformer around [targets] with its pivot at [pivotCanvas] (canvas pixels, y down),
 * or at the bottom centre of the targets' rest bounds.  The targets move under it without moving.
 *
 * @return Pair The model and the new rotation's id.
 */
private fun createRotation(model: PuppetModel, targets: List<RigTarget>, pivotCanvas: FloatArray?, id: String?, name: String?): Pair<PuppetModel, DeformerId> {
	val (drawables, deformers) = outermost(model, targets)

	if (drawables.isEmpty() && deformers.isEmpty()) {
		throw RigError("create_rotation: nothing to wrap")
	}

	val parent = commonAncestor(model, drawables.map { d -> model.drawables.first { it.id == d }.parentDeformerId } + deformers.map { model.deformerById.getValue(it).parent })
	val pivotWorld =
		pivotCanvas?.let { canvasToWorld(it) } ?: run {
			val bounds = boundsOf(carriedWorldPoints(model, drawables, deformers))
			floatArrayOf((bounds[0] + bounds[1]) / 2f, bounds[2])
		}
	val space = parentSpaceAt(model, parent) ?: throw RigError("create_rotation: the parent space does not resolve")
	val origin = intoParent(space, pivotWorld)
	val rotationId = deformerIdFor(model, id, "Rotation")
	val part = drawables.firstOrNull()?.let { model.partByDrawable()[it] } ?: deformers.firstOrNull()?.let { model.deformerById[it]?.partId }
	val rotation =
		Deformer.Rotation(
			id = rotationId,
			name = name ?: id ?: model.freshDeformerName("Rotation"),
			parent = parent,
			partId = part,
			baseAngle = 0f,
			geometryGrid = KeyformGrid(emptyList(), listOf(KeyformCell(IntArray(0), RotationPivotForm(origin[0], origin[1], 0f, 1f)))),
		)
	val insertAt = model.deformers.indexOfFirst { it.id in deformers }.takeIf { it >= 0 } ?: model.deformers.size
	val withRotation = model.copy(deformers = model.deformers.toMutableList().apply { add(insertAt, rotation) })

	return rehome(model, withRotation, rotationId, drawables, deformers) to rotationId
}

/**
 * Binds [owner]'s geometry to [parameter] the way Cubism does: keys at the parameter's minimum, default and
 * maximum, each holding the current form, so binding alone changes nothing on screen.  A no-op when the
 * owner already keys the parameter.
 *
 * @param PuppetModel  model     The model.
 * @param KeyformOwner owner     The drawable or deformer.
 * @param Parameter    parameter The parameter.
 * @return PuppetModel The model.
 */
private fun bound(model: PuppetModel, owner: KeyformOwner, parameter: Parameter): PuppetModel =
	when (owner) {
		is KeyformOwner.Drawable ->
			model.copy(
				drawables =
					model.drawables.map { drawable ->
						if (drawable.id != owner.id) {
							drawable
						} else {
							val zero = MeshDeltaForm(FloatArray((drawable.mesh?.vertexCount ?: 0) * 2))
							drawable.copy(geometryGrid = drawable.geometryGrid.withAxisSeeded(parameter, zero) ?: throw RigError("cannot bind ${owner.id.raw} to ${parameter.id.raw}"))
						}
					},
			)

		is KeyformOwner.Deformer ->
			model.copy(
				deformers =
					model.deformers.map { deformer ->
						when {
							deformer.id != owner.id -> deformer
							deformer is Deformer.Warp -> {
								val grid = deformer.geometryGrid ?: throw RigError("${owner.id.raw} has no keyforms")
								deformer.copy(geometryGrid = grid.withAxisSeeded(parameter, grid.cells.first().form) ?: throw RigError("cannot bind ${owner.id.raw} to ${parameter.id.raw}"))
							}
							deformer is Deformer.Rotation -> {
								val grid = deformer.geometryGrid ?: throw RigError("${owner.id.raw} has no keyforms")
								deformer.copy(geometryGrid = grid.withAxisSeeded(parameter, grid.cells.first().form) ?: throw RigError("cannot bind ${owner.id.raw} to ${parameter.id.raw}"))
							}
							else -> deformer
						}
					},
			)

		else -> throw RigError("only drawables and deformers carry geometry keyforms")
	}

/**
 * Applies a batch of rig operations to a project atomically: all of them land, or none.
 *
 * Operations (`op`):
 *   create_warp     targets[], rows=3, columns=3, margin=10 (percent), id?, name?
 *   create_rotation targets[], pivot? [x, y] canvas px (default: bottom centre of targets), id?, name?
 *   reparent        child, parent (null = root): moves a drawable or deformer without moving it at rest
 *   bind            owner, parameter: keys at the parameter's min / default / max, each the current form
 *   add_key         owner, parameter, value: inserts a key holding the interpolated form (binds first if needed)
 *   remove_key      owner, parameter, index
 *   mirror_keyforms source, target, parameterMap?, flip?: mirror a deformer's keyforms onto its counterpart
 *   glue            meshA, meshB, pairs? [[a, b]], tolerance=2 px, weight=0.5 (weightA/weightB): weld seams
 *   unglue          meshA, meshB
 *   skin            drawable, joints [[x, y], ...] (canvas px, root first) or root [x, y] + segments=4, id?:
 *                   Cubism skinning — mesh cut per bone, nested rotation chain, seams glued
 *   face_xy         warp, angle=10, depth=1.15, parameterX/Y: face XY auto generation (starting point)
 *   rename          target, name
 *
 * @param File      projectDir The project.
 * @param JsonArray operations The operations.
 * @return JsonObject Per-operation results (new ids) and the deformer count.
 */
fun applyRigOperations(projectDir: File, operations: JsonArray): JsonObject {
	val project = ForgeProject(projectDir)
	val loaded = loadPuppet(project)
	var model = loaded.model
	val results = ArrayList<JsonElement>()

	for ((index, element) in operations.withIndex()) {
		val operation = element.jsonObject
		val op = operation["op"]?.jsonPrimitive?.contentOrNull ?: throw RigError("operation $index has no 'op'")
		fun string(key: String): String = operation[key]?.jsonPrimitive?.contentOrNull ?: throw RigError("$op: missing '$key'")
		fun optionalString(key: String): String? = (operation[key] as? JsonPrimitive)?.contentOrNull
		fun targets(): List<RigTarget> = (operation["targets"] as? JsonArray ?: throw RigError("$op: missing 'targets'")).map { resolve(model, it.jsonPrimitive.content) }
		fun owner(): KeyformOwner =
			when (val target = resolve(model, string("owner"))) {
				is RigTarget.Drawable -> KeyformOwner.Drawable(target.id)
				is RigTarget.Deformer -> KeyformOwner.Deformer(target.id)
				is RigTarget.Part -> KeyformOwner.Part(target.id)
			}
		fun parameter() = model.parameters.firstOrNull { it.id.raw == string("parameter") } ?: throw RigError("$op: unknown parameter '${string("parameter")}'")

		try {
			when (op) {
				"create_warp" -> {
					val (next, id) =
						createWarp(
							model, targets(),
							operation["rows"]?.jsonPrimitive?.intOrNull ?: 3,
							operation["columns"]?.jsonPrimitive?.intOrNull ?: 3,
							operation["margin"]?.jsonPrimitive?.floatOrNull ?: 10f,
							optionalString("id"), optionalString("name"),
						)
					model = next
					results.add(JsonPrimitive(id.raw))
				}

				"create_rotation" -> {
					val pivot = (operation["pivot"] as? JsonArray)?.let { floatArrayOf(it[0].jsonPrimitive.float, it[1].jsonPrimitive.float) }
					val (next, id) = createRotation(model, targets(), pivot, optionalString("id"), optionalString("name"))
					model = next
					results.add(JsonPrimitive(id.raw))
				}

				"reparent" -> {
					val child = resolve(model, string("child"))
					val parentKey = optionalString("parent")
					val parent = parentKey?.let { key -> (resolve(model, key) as? RigTarget.Deformer)?.id ?: throw RigError("reparent: '$key' is not a deformer") }
					model =
						when (child) {
							is RigTarget.Drawable -> rehome(model, model, parent, listOf(child.id), emptyList())
							is RigTarget.Deformer -> {
								if (parent != null && model.deformerChain(parent).any { it.id == child.id }) {
									throw RigError("reparent: '${parent.raw}' is inside '${child.id.raw}'")
								}

								rehome(model, model, parent, emptyList(), listOf(child.id))
							}

							is RigTarget.Part -> throw RigError("reparent: parts are moved in the part tree, not under deformers")
						}
					results.add(JsonNull)
				}

				"bind" -> {
					model = bound(model, owner(), parameter())
					results.add(JsonNull)
				}

				"add_key" -> {
					val keyOwner = owner()
					val keyParameter = parameter()
					val value = operation["value"]?.jsonPrimitive?.float ?: throw RigError("add_key: missing 'value'")
					val withAxis = bound(model, keyOwner, keyParameter)
					val next = withAxis.withGeometryKeyInserted(keyOwner, keyParameter, value)
					// Inserting a key that binding already seeded leaves the grid as it is; that is success.
					model = next
					results.add(JsonNull)
				}

				"remove_key" -> {
					val next = model.withGeometryKeyRemoved(owner(), parameter(), operation["index"]?.jsonPrimitive?.int ?: throw RigError("remove_key: missing 'index'"))

					if (next === model) {
						throw RigError("remove_key: refused (would leave a deformer without keyforms, or no such key)")
					}

					model = next
					results.add(JsonNull)
				}

				"mirror_keyforms" -> {
					val source = (resolve(model, string("source")) as? RigTarget.Deformer)?.id ?: throw RigError("mirror_keyforms: source must be a deformer")
					val target = (resolve(model, string("target")) as? RigTarget.Deformer)?.id ?: throw RigError("mirror_keyforms: target must be a deformer")
					val parameterMap = (operation["parameterMap"] as? JsonObject)?.mapValues { it.value.jsonPrimitive.content } ?: emptyMap()
					val flip = (operation["flip"] as? JsonArray)?.map { it.jsonPrimitive.content }?.toSet() ?: emptySet()
					model = mirrorKeyforms(model, source, target, parameterMap, flip)
					results.add(JsonNull)
				}

				"glue" -> {
					val meshA = (resolve(model, string("meshA")) as? RigTarget.Drawable)?.id ?: throw RigError("glue: meshA must be a drawable")
					val meshB = (resolve(model, string("meshB")) as? RigTarget.Drawable)?.id ?: throw RigError("glue: meshB must be a drawable")
					val pairs = (operation["pairs"] as? JsonArray)?.map { pair -> pair.jsonArray[0].jsonPrimitive.int to pair.jsonArray[1].jsonPrimitive.int }
					val weight = operation["weight"]?.jsonPrimitive?.floatOrNull ?: 0.5f
					val (next, count) =
						glued(
							model, meshA, meshB, pairs,
							operation["tolerance"]?.jsonPrimitive?.floatOrNull ?: 2f,
							operation["weightA"]?.jsonPrimitive?.floatOrNull ?: weight,
							operation["weightB"]?.jsonPrimitive?.floatOrNull ?: weight,
							optionalString("id"),
						)
					model = next
					results.add(JsonPrimitive(count))
				}

				"unglue" -> {
					val meshA = (resolve(model, string("meshA")) as? RigTarget.Drawable)?.id ?: throw RigError("unglue: meshA must be a drawable")
					val meshB = (resolve(model, string("meshB")) as? RigTarget.Drawable)?.id ?: throw RigError("unglue: meshB must be a drawable")
					model = model.copy(glues = model.glues.filterNot { (it.meshA == meshA && it.meshB == meshB) || (it.meshA == meshB && it.meshB == meshA) })
					results.add(JsonNull)
				}

				"skin" -> {
					val target = (resolve(model, string("drawable")) as? RigTarget.Drawable)?.id ?: throw RigError("skin: 'drawable' must be a drawable")
					val joints =
						(operation["joints"] as? JsonArray)?.map { floatArrayOf(it.jsonArray[0].jsonPrimitive.float, it.jsonArray[1].jsonPrimitive.float) }
							?: run {
								val root = operation["root"] as? JsonArray ?: throw RigError("skin: give 'joints' or 'root' + 'segments'")
								straightJoints(model, target, floatArrayOf(root[0].jsonPrimitive.float, root[1].jsonPrimitive.float), operation["segments"]?.jsonPrimitive?.intOrNull ?: 4)
							}
					val skin = skinned(model, target, joints, optionalString("id") ?: target.raw)
					model = skin.model
					results.add(buildJsonObject {
						put("segments", buildJsonArray { skin.segments.forEach { add(JsonPrimitive(it.raw)) } })
						put("rotations", buildJsonArray { skin.rotations.forEach { add(JsonPrimitive(it.raw)) } })
					})
				}

				"face_xy" -> {
					val warp = (resolve(model, string("warp")) as? RigTarget.Deformer)?.id ?: throw RigError("face_xy: 'warp' must be a deformer")
					model =
						faceXY(
							model, warp,
							operation["angle"]?.jsonPrimitive?.floatOrNull ?: 10f,
							operation["depth"]?.jsonPrimitive?.floatOrNull ?: 1.15f,
							optionalString("parameterX") ?: "ParamAngleX",
							optionalString("parameterY") ?: "ParamAngleY",
						)
					results.add(JsonNull)
				}

				"rename" -> {
					val name = string("name")
					model =
						when (val target = resolve(model, string("target"))) {
							is RigTarget.Drawable -> model.copy(drawables = model.drawables.map { if (it.id == target.id) it.copy(name = name) else it })
							is RigTarget.Deformer ->
								model.copy(
									deformers =
										model.deformers.map { deformer ->
											when {
												deformer.id != target.id -> deformer
												deformer is Deformer.Warp -> deformer.copy(name = name)
												deformer is Deformer.Rotation -> deformer.copy(name = name)
												else -> deformer
											}
										},
								)
							is RigTarget.Part -> model.copy(parts = model.parts.map { if (it.id == target.id) it.copy(name = name) else it })
						}
					results.add(JsonNull)
				}

				else -> throw RigError("unknown op '$op'")
			}
		} catch (failure: RigError) {
			throw RigError("operation $index ($op): ${failure.message}")
		}
	}

	savePuppet(project, loaded, model)

	return buildJsonObject {
		put("results", buildJsonArray { results.forEach { add(it) } })
		put("deformers", model.deformers.size)
		put("drawables", model.drawables.size)
	}
}
