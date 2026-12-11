package
{
   import net.wg.gui.lobby.techtree.controls.NationButton;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol9")]
   public dynamic class NationButtonSkinned extends NationButton
   {
      
      public function NationButtonSkinned()
      {
         addFrameScript(6,this.frame7,14,this.frame15,21,this.frame22,28,this.frame29,38,this.frame39,46,this.frame47,53,this.frame54);
         super();
         this.__setProp_ico_NationButtonSkinned_ico_0();
         this.__setProp_icoAdd_NationButtonSkinned_icoAdd_0();
      }
      
      internal function __setProp_ico_NationButtonSkinned_ico_0() : *
      {
         try
         {
            ico["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         ico.UIID = 22282244;
         ico.enabled = true;
         ico.enableInitCallback = false;
         ico.visible = true;
         try
         {
            ico["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function __setProp_icoAdd_NationButtonSkinned_icoAdd_0() : *
      {
         try
         {
            icoAdd["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         icoAdd.UIID = 22282243;
         icoAdd.enabled = true;
         icoAdd.enableInitCallback = false;
         icoAdd.visible = true;
         try
         {
            icoAdd["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
      
      internal function frame7() : *
      {
         stop();
      }
      
      internal function frame15() : *
      {
         stop();
      }
      
      internal function frame22() : *
      {
         stop();
      }
      
      internal function frame29() : *
      {
         stop();
      }
      
      internal function frame39() : *
      {
         stop();
      }
      
      internal function frame47() : *
      {
         stop();
      }
      
      internal function frame54() : *
      {
         stop();
      }
   }
}

