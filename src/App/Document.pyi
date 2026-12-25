from PropertyContainer import PropertyContainer
from DocumentObject import DocumentObject
from typing import Final, List, Optional, Tuple, Sequence


class Document(PropertyContainer):
    """
    This is a Document class
    Author: Juergen Riegel
    Licence: LGPL
    """

    DependencyGraph: Final[str] = ""
    """The dependency graph as GraphViz text"""

    ActiveObject: Final[DocumentObject] = None
    """The last created object in this document"""

    Objects: Final[List[DocumentObject]] = []
    """The list of objects in this document"""

    TopologicalSortedObjects: Final[List[DocumentObject]] = []
    """The list of objects in this document in topological sorted order"""

    RootObjects: Final[List[DocumentObject]] = []
    """The list of root objects in this document"""

    RootObjectsIgnoreLinks: Final[List[DocumentObject]] = []
    """The list of root objects in this document ignoring references from links."""

    UndoMode: int = 0
    """The Undo mode of the Document (0 = no Undo, 1 = Undo/Redo)"""

    MaxUndoStackSize: int = 20
    """The maximum number of Undo steps kept (FoamCAD BUG-242: settable without a GUI)"""

    UndoRedoMemSize: Final[int] = 0
    """The size of the Undo stack in byte"""

    UndoCount: Final[int] = 0
    """Number of possible Undos"""

    RedoCount: Final[int] = 0
    """Number of possible Redos"""

    UndoNames: Final[List[str]] = []
    """A list of Undo names"""

    RedoNames: Final[List[str]] = []
    """A List of Redo names"""

    Name: Final[str] = ""
    """The internal name of the document"""

    RecomputesFrozen: bool = False
    """Returns or sets if automatic recomputes for this document are disabled."""

    HasPendingTransaction: Final[bool] = False
    """Check if there is a pending transaction"""

    InList: Final[List["Document"]] = []
    """A list of all documents that link to this document."""

    OutList: Final[List["Document"]] = []
    """A list of all documents that this document links to."""

    Restoring: Final[bool] = False
    """Indicate if the document is restoring"""

    Partial: Final[bool] = False
    """Indicate if the document is partially loaded"""

    Importing: Final[bool] = False
    """Indicate if the document is importing. Note the document will also report Restoring while importing"""

    Recomputing: Final[bool] = False
    """Indicate if the document is recomputing"""

    Transacting: Final[bool] = False
    """Indicate whether the document is undoing/redoing"""

    ApplyingChangeSet: Final[bool] = False
    """FoamCAD: True while applyChangeSet() is writing into this document"""

    ChangeSeq: Final[int] = 0
    """FoamCAD: monotonic change-journal sequence number (one per recorded event)"""

    ChangeTombFloor: Final[int] = 0
    """FoamCAD: oldest sequence number for which exportChangeSet() is complete; older raises ResyncRequired"""

    OldLabel: Final[str] = ""
    """Contains the old label before change"""

    Temporary: Final[bool] = False
    """Check if this is a temporary document"""

    def save(self) -> None:
        """
        Save the document to disk
        """
        ...

    def saveAs(self) -> None:
        """
        Save the document under a new name to disk
        """
        ...

    def saveCopy(self, path: str, ownFolder: bool = False) -> None:
        """
        Save a copy of the document under a new name to disk.
        With ownFolder the links to other files are written relative to the folder of the copy.
        """
        ...

    def beginSaveCopy(self, path: str, skipThumbnail: bool = True, guiOnly: bool = False,
                      omit: Sequence[str] = ()) -> dict:
        """
        FoamCAD: start a sliced save-copy session (see stepSaveCopy). Returns the
        manifest {"objects": count, "digest": hex} taken at this moment.
        With guiOnly the file at exactly `path` is a zip holding only the entries the Gui
        registers (GuiDocument.xml, then the thumbnail): the sidecar appended to a
        worker-written document. No Document.xml, no backup policy, no save signals.
        omit: names of document properties left out of the copy (BUG-2664: a replica copy
        omits the workflow history no worker reads).
        """
        ...

    def stepSaveCopy(self, budgetMs: float = 30.0) -> str:
        """
        FoamCAD: run one slice of at most budgetMs milliseconds. Returns "running",
        "done" (file complete and moved into place), "aborted" (the document changed;
        nothing written, see saveCopyAbortReason) or "idle" (no session).
        """
        ...

    def abortSaveCopy(self, reason: str = "") -> None:
        """
        FoamCAD: discard the open save-copy session and its partial file.
        """
        ...

    def isSavingCopy(self) -> bool:
        """
        FoamCAD: True while a save-copy session is open on this document.
        """
        ...

    def saveCopyAbortReason(self) -> str:
        """
        FoamCAD: why the last save-copy session was aborted ("" if it was not).
        """
        ...

    def beginExternalSave(self, path: str = None) -> dict:
        """
        FoamCAD: first half of a save whose archive is written elsewhere (a replica process).
        Does what save() does before writing (Tip, LastModifiedDate, signalStartSave) and
        returns {"target": canonical path, "tmp": where to write, "policy": bool,
        "ownFile": bool}. path defaults to FileName.
        """
        ...

    def finishExternalSave(self, tmp: str, target: str) -> bool:
        """
        FoamCAD: second half: move the finished archive tmp onto target with the backup
        policy of save(), then signalFinishSave. tmp is removed if that fails.
        """
        ...

    def setSaveHook(self, hook: object) -> None:
        """
        FoamCAD: hook(doc, saveAs: bool) -> bool is asked first by Gui save and save-as;
        True means it handled the save. None clears it. An exception is reported and the
        stock save runs.
        """
        ...

    def beginRestore(self, path: str) -> None:
        """
        FoamCAD: start a stepped open of `path` into this new, empty document (made with
        App.newDocument). Drive it with stepRestore from a timer.
        """
        ...

    def stepRestore(self, budgetMs: float = 8.0) -> str:
        """
        FoamCAD: run one slice of at most about budgetMs. Returns "running", "done" (the
        document is open and active), "aborted" (abortRestore or an unreadable file; close
        the document), "linked" (the file links other documents; close this one and open
        synchronously) or "idle" (no session).
        """
        ...

    def abortRestore(self, reason: str = "") -> None:
        """
        FoamCAD: end the stepped open; the half-open document must then be closed.
        """
        ...

    def isRestoringStepped(self) -> bool:
        """
        FoamCAD: True while a stepped open is in progress on this document.
        """
        ...

    def restoreAbortReason(self) -> str:
        """
        FoamCAD: why the last stepped open ended without "done" ("" if it did not).
        """
        ...

    def restoreStage(self) -> str:
        """
        FoamCAD: "header", "objects", "objectdata", "files", "after", "done" or "".
        """
        ...

    def restoreProgress(self) -> float:
        """
        FoamCAD: 0..1 across the whole stepped open.
        """
        ...

    def restoreSlowestItem(self) -> Tuple[str, float]:
        """
        FoamCAD (BUG-4271): the slowest object or data file of the last stepRestore slice and its
        milliseconds, e.g. ("file PartShape12.brp (Body012.Shape)", 84.2); ("", 0.0) before the first slice.
        """
        ...

    def exportChangeSet(self, from_seq: int) -> Tuple[bytes, dict]:
        """
        FoamCAD: export everything that changed since journal sequence from_seq as a
        self-contained ZIP change set. Returns (data, info) with
        info = {"from", "to", "objects", "deleted", "created"}.
        Raises FoamApp.ResyncRequired when from_seq is older than ChangeTombFloor or newer
        than ChangeSeq (the peer must be rebuilt from a full snapshot instead).
        """
        ...

    def beginExportChangeSet(self, from_seq: int) -> int:
        """
        FoamCAD (BUG-3299): exportChangeSet() whose ZIP is written on a background thread.
        Checks, journals and takes the set's data now (owner thread); returns a job number for
        pollExportChangeSet / waitExportChangeSet / discardExportChangeSet.
        Raises FoamApp.ResyncRequired like exportChangeSet().
        """
        ...

    def pollExportChangeSet(self, job: int) -> Optional[Tuple[bytes, dict]]:
        """
        FoamCAD (BUG-3299): None while the export is being written, else (data, info) as
        exportChangeSet() returns them; the job is then forgotten. Raises RuntimeError if the
        write failed, KeyError for an unknown job.
        """
        ...

    def waitExportChangeSet(self, job: int, wait_ms: int = -1) -> bool:
        """
        FoamCAD (BUG-3299): wait (without the GIL, any thread) until the export is written,
        at most wait_ms (-1: no limit). True when it is (or the job is gone).
        """
        ...

    def discardExportChangeSet(self, job: int) -> None:
        """
        FoamCAD (BUG-3299): forget an export whose result is not wanted.
        """
        ...

    def applyChangeSet(
        self,
        data: bytes,
        *,
        strict: bool = True,
        record: bool = False,
        adopt_seq: bool = True,
        rederive_expressions: bool = False,
    ) -> dict:
        """
        FoamCAD: apply a change set made by exportChangeSet() inside the caller's open
        transaction (so it is one undo step). strict=True requires the set's base sequence to
        equal ChangeSeq; strict=False is the merge mode and refuses when any object or property
        in the set was modified here after the set's base. record=True journals the changes as
        new events of this document; record=False (replica) journals them at the set's target
        sequence and, with adopt_seq=True, sets ChangeSeq to it. Nothing is recomputed.
        Raises FoamApp.ChangeSetConflict (document untouched) when the set cannot be applied.
        Returns the same info dict as exportChangeSet().
        """
        ...

    def changedSince(self, from_seq: int) -> dict:
        """
        FoamCAD: {"changed": [[id, name, [property names]]], "deleted": [[id, name]], "to": ChangeSeq}
        without serialising anything. Raises FoamApp.ResyncRequired like exportChangeSet().
        """
        ...

    def reserveObjectIds(self, n: int) -> int:
        """
        FoamCAD: reserve n consecutive object ids; returns the first one of the block.
        """
        ...

    def setNextObjectId(self, next_id: int) -> int:
        """
        FoamCAD: make the next object created here get id next_id (only ever raises the counter;
        use on a replica to allocate inside a block reserved on the master). Returns the id the
        next object will get.
        """
        ...

    def adoptChangeSeq(self, seq: int) -> None:
        """
        FoamCAD: after a full snapshot (saveCopy file opened with ids preserved) set ChangeSeq to
        the master's sequence and make it the journal floor (older export bases need a resync).
        """
        ...

    def load(self) -> None:
        """
        Load the document from the given path
        """
        ...

    def restore(self) -> None:
        """
        Restore the document from disk
        """
        ...

    def isSaved(self) -> bool:
        """
        Checks if the document is saved
        """
        ...

    def getProgramVersion(self) -> str:
        """
        Get the program version that a project file was created with
        """
        ...

    def getFileName(self) -> str:
        """
        For a regular document it returns its file name property.
        For a temporary document it returns its transient directory.
        """
        ...

    def getUniqueObjectName(self, objName: str) -> str:
        """
        getUniqueObjectName(objName) -> objName

        Return the same name, or the name made unique, for Example Box -> Box002 if there are conflicting name
        already in the document.

        ObjName : str
        Object name.
        """
        ...

    def mergeProject(self) -> None:
        """
        Merges this document with another project file
        """
        ...

    def exportGraphviz(self) -> None:
        """
        Export the dependencies of the objects as graph
        """
        ...

    def openTransaction(self, name: str) -> None:
        """
                openTransaction(name) - Open a new Undo/Redo transaction.

        This function no long creates a new transaction, but calls
        FoamApp.setActiveTransaction(name) instead, which will auto creates a
        transaction with the given name when any change happed in any opened document.
        If more than one document is changed, all newly created transactions will have
        the same internal ID and will be undo/redo together.
        """
        ...

    def abortTransaction(self) -> None:
        """
        Abort an Undo/Redo transaction (rollback)
        """
        ...

    def commitTransaction(self) -> None:
        """
        Commit an Undo/Redo transaction
        """
        ...

    def addObject(
        self,
        *,
        type: str,
        name: str = None,
        objProxy: object = None,
        viewProxy: object = None,
        attach: bool = False,
        viewType: str = None,
    ) -> DocumentObject:
        """
        addObject(type, name=None, objProxy=None, viewProxy=None, attach=False, viewType=None)

        Add an object to document

        type (String): the type of the document object to create.
        name (String): the optional name of the new object.
        objProxy (Object): the Python binding object to attach to the new document object.
        viewProxy (Object): the Python binding object to attach the view provider of this object.
        attach (Boolean): if True, then bind the document object first before adding to the document
                to allow Python code to override view provider type. Once bound, and before adding to
                the document, it will try to call Python binding object's attach(obj) method.
        viewType (String): override the view provider type directly, only effective when attach is False.
        """
        ...

    def addProperty(
        self,
        *,
        type: str,
        name: str,
        group: str = "",
        doc: str = "",
        attr: int = 0,
        read_only: bool = False,
        hidden: bool = False,
        locked: bool = False,
    ) -> "Document":
        """
        addProperty(type: string, name: string, group="", doc="", attr=0, read_only=False, hidden=False, locked=False) -- Add a generic property.
        """
        ...

    def removeProperty(self, string: str) -> None:
        """
        removeProperty(string) -- Remove a generic property.
        Note, you can only remove user-defined properties but not built-in ones.
        """
        ...

    def removeObject(self) -> None:
        """
        Remove an object from the document
        """
        ...

    def copyObject(
        self,
        object: DocumentObject,
        *,
        recursive: bool = False,
        return_all: bool = False,
    ) -> Tuple[DocumentObject, ...]:
        """
        copyObject(object, recursive=False, return_all=False)
        Copy an object or objects from another document to this document.

        object: can either be a single object or sequence of objects
        recursive: if True, also recursively copies internal objects
        return_all: if True, returns all copied objects, or else return only the copied
                    object corresponding to the input objects.
        """
        ...

    def moveObject(
        self, object: DocumentObject, with_dependencies: bool = False
    ) -> DocumentObject:
        """
        moveObject(object, bool with_dependencies = False)
        Transfers an object from another document to this document.

        object: can either a single object or sequence of objects
        with_dependencies: if True, all internal dependent objects are copied too.
        """
        ...

    def importLinks(self, object: DocumentObject = None) -> Tuple[DocumentObject, ...]:
        """
        importLinks(object|[object...])

        Import any externally linked object given a list of objects in
        this document.  Any link type properties of the input objects
        will be automatically reassigned to the imported object

        If no object is given as input, it import all externally linked
        object of this document.
        """
        ...

    def undo(self) -> None:
        """
        Undo one transaction
        """
        ...

    def redo(self) -> None:
        """
        Redo a previously undone transaction
        """
        ...

    def clearUndos(self) -> None:
        """
        Clear the undo stack of the document
        """
        ...

    def clearDocument(self) -> None:
        """
        Clear the whole document
        """
        ...

    def setClosable(self, closable: bool) -> None:
        """
        Set a flag that allows or forbids to close a document
        """
        ...

    def isClosable(self) -> bool:
        """
        Check if the document can be closed. The default value is True
        """
        ...

    def setAutoCreated(self, autoCreated: bool) -> None:
        """
        Set a flag that indicates if a document is autoCreated
        """
        ...

    def isAutoCreated(self) -> bool:
        """
        Check if the document is autoCreated. The default value is False
        """
        ...

    def recompute(self, objs: Sequence[DocumentObject] = None) -> int:
        """
        recompute(objs=None): Recompute the document and returns the amount of recomputed features
        """
        ...

    def mustExecute(self) -> bool:
        """
        Check if any object must be recomputed
        """
        ...

    def purgeTouched(self) -> None:
        """
        Purge the touched state of all objects
        """
        ...

    def isTouched(self) -> bool:
        """
        Check if any object is in touched state
        """
        ...

    def getObject(self, name: str) -> DocumentObject:
        """
        Return the object with the given name
        """
        ...

    def getObjectsByLabel(self, label: str) -> List[DocumentObject]:
        """
        Return the objects with the given label name.
        NOTE: It's possible that several objects have the same label name.
        """
        ...

    def findObjects(
        self, *, Type: str = None, Name: str = None, Label: str = None
    ) -> List[DocumentObject]:
        """
        findObjects([Type=string], [Name=string], [Label=string]) -> list
        Return a list of objects that match the specified type, name or label.
        Name and label support regular expressions. All parameters are optional.
        """
        ...

    def getLinksTo(
        self, obj: DocumentObject, options: int = 0, maxCount: int = 0
    ) -> Tuple[DocumentObject, ...]:
        """
        getLinksTo(obj, options=0, maxCount=0): return objects linked to 'obj'

        options: 1: recursive, 2: check link array. Options can combine.
        maxCount: to limit the number of links returned
        """
        ...

    def supportedTypes(self) -> List[str]:
        """
        A list of supported types of objects
        """
        ...

    def getTempFileName(self) -> str:
        """
        Returns a file name with path in the temp directory of the document.
        """
        ...

    def getDependentDocuments(self, sort: bool = True) -> List[DocumentObject]:
        """
        getDependentDocuments(sort=True)

        Returns a list of documents that this document directly or indirectly links to including itself.

        sort: whether to topologically sort the return list
        """
        ...
