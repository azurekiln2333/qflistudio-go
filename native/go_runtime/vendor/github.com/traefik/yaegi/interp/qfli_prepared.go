package interp

import (
	"context"
	"fmt"
	"path"
	"path/filepath"
	"reflect"
)

type preparedSourcePackage struct {
	roots        []*node
	scope        *scope
	initializers []*node
	globals      *node
}

// EvalPreparedPathWithContext evaluates a fresh entry package in one execution
// epoch. Source imports are compiled with their globals/init/main deferred until
// the selected main is present in the actual filename/build-constraint view.
// The default import, EvalPath, test and debugger paths keep their init timing.
func (interp *Interpreter) EvalPreparedPathWithContext(ctx context.Context, importPath, entryPath string) (reflect.Value, error) {
	return interp.executeWithContext(ctx, func() (reflect.Value, error) {
		if interp.preparedSources != nil || interp.srcPkg[importPath] != nil {
			return reflect.Value{}, fmt.Errorf("prepared execution requires a fresh entry package")
		}
		var packages []preparedSourcePackage
		interp.preparedSources = &packages
		defer func() { interp.preparedSources = nil }()
		if _, err := interp.importSrc(mainID, importPath, NoTest); err != nil {
			return reflect.Value{}, err
		}
		gs := interp.scopes[importPath]
		if gs == nil || interp.pkgNames[importPath] != mainID {
			return reflect.Value{}, fmt.Errorf("selected entry %s is excluded from the Go package by its filename or build constraints", entryPath)
		}
		main := gs.sym[mainID]
		if main == nil || main.node == nil || path.Clean(filepath.ToSlash(interp.fset.Position(main.node.pos).Filename)) != path.Clean(filepath.ToSlash(entryPath)) {
			return reflect.Value{}, fmt.Errorf("selected entry %s is excluded from the Go package by its filename or build constraints", entryPath)
		}
		// Generate every execution node before permitting any user initializer.
		// Dependencies entered the queue before their importing package.
		for index := range packages {
			prepared := &packages[index]
			for _, root := range prepared.roots {
				if err := genRun(root); err != nil {
					return reflect.Value{}, err
				}
			}
			globals, err := genGlobalVars(prepared.roots, prepared.scope)
			if err != nil {
				return reflect.Value{}, err
			}
			prepared.globals = globals
		}
		interp.preparedSources = nil
		for _, prepared := range packages {
			for _, root := range prepared.roots {
				interp.run(root, nil)
			}
			interp.run(prepared.globals, nil)
			for _, initializer := range prepared.initializers {
				interp.run(initializer, interp.frame)
			}
		}
		return reflect.Value{}, nil
	})
}
